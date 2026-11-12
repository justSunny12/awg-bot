"""_promote.py — повышение второго интерфейса до основного на финале переезда, отметки
«стал основным» и «ждёт перезапуска», снятие интерфейса и уборка прежних сборок ядра."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.migration._common import PROMOTED_KEY, RESTART_KEY, log
from awgbot.agent.migration._ports import HostError

if TYPE_CHECKING:
    from awgbot.agent.migration._ports import Host
    from awgbot.agent.migration.ops import Migration


def promote(m: Migration) -> str:
    """Второй интерфейс становится ОСНОВНЫМ: все устройства уже на нём.

    Без этого шага переезд заканчивался наполовину: пиры жили на новом
    интерфейсе, а бот по-прежнему считал основным старый — и каждое НОВОЕ
    устройство рождалось там, то есть на параметрах, ради ухода от которых
    всё и затевалось. При смене поколения это хуже вдвойне: новое
    устройство получало бы ядро, которое вот-вот перестанет обслуживаться.

    Переписываем деплой-значения в app.yaml (интерфейс, подсеть, порт,
    идентификатор протокола нового поколения), гасим старый интерфейс и
    поднимаем применённое поколение до цели переезда. Константы config
    читаются при старте, поэтому вызывающий обязан перезапустить бота —
    имя интерфейса возвращается именно для этого.
    """
    old_if, new_if = m.p.setup.awg_interface(), m.p.setup.migration_interface()
    new_prefix = m.p.setup.migration_subnet_prefix()
    if not new_if or not new_prefix or new_if == old_if:
        return ""
    try:
        port = int(m.p.peers.server_params(new_if)["listen_port"])
    except (HostError, KeyError, TypeError, ValueError) as e:
        log.warning("promote: порт %s не прочитан, основной интерфейс не меняю: %s",
                    new_if, e)
        return ""
    target, applied = m.p.generation.target(), m.p.generation.applied()
    try:
        m.p.setup.set_value("app.awg.interface", new_if)
        m.p.setup.set_value("app.network.subnet_prefix", new_prefix)
        m.p.setup.set_value("app.network.subnet_cidr", f"{new_prefix}.0/24")
        m.p.setup.set_value("app.network.server_port", port)
        # Идентификатор протокола вморожен в каждую выданную ссылку. Меняем
        # только вместе с поколением: у двойников он уже новый, и теперь
        # таким же должны рождаться все следующие устройства.
        if target > applied and m.p.generation.protocol_id():
            m.p.setup.set_value("app.awg.protocol_id", m.p.generation.protocol_id())
        m.p.setup.set_value("app.awg.migration_interface", "")
        m.p.setup.set_value("app.awg.migration_subnet_prefix", "")
    except Exception as e:                                # noqa: BLE001
        log.warning("promote: app.yaml не переписан: %s", e)
        return ""
    # DNS пользователей: адрес двойников становится адресом всех, старый — со
    # старым интерфейсом — снимается с резолвера.
    try:
        m.p.resolver.on_promote(m.p.setup.subnet_prefix())
    except Exception as e:                                # noqa: BLE001
        log.warning("promote: DNS пользователей не переписан: %s", e)
    if target > applied:
        m.p.generation.write_state(applied=target, target=0)
    else:
        m.p.generation.write_state(target=0)
    m.p.hooks.retire_interface(old_if)
    if target > applied:
        # Смена поколения: прежнюю сборку ядра держали до этого момента —
        # пока старый интерфейс обслуживал людей, путь назад был нужен.
        # Теперь она мусор в /usr/src и в DKMS.
        m.p.hooks.prune_old_kernel_builds()
    m.store.put(PROMOTED_KEY, new_if)
    # Отметка «ждёт перезапуска» живёт до старта нового процесса: config.*
    # прочитаны прежним, и до перезапуска бот считает основным погашенный
    # интерфейс — монитор по ней молчит, выдача устройств отказывает.
    m.store.put(RESTART_KEY, new_if)
    log.info("переезд: основным интерфейсом стал %s (поколение %s)", new_if, target)
    return new_if


def restart_pending(m: Migration) -> str:
    """Имя интерфейса, ставшего основным на финале, пока бот не перезапущен
    (константы config ещё от погашенного интерфейса); пусто — ждать нечего."""
    return m.store.get(RESTART_KEY) or ""


def restart_done(m: Migration) -> None:
    """Старт нового процесса: деплой-значения перечитаны — отметка снимается."""
    if m.store.get(RESTART_KEY):
        m.store.put(RESTART_KEY, "")


def promoted_pop(m: Migration) -> str:
    """Имя интерфейса, ставшего основным на финале переезда, — один раз.
    Вызывающий показывает это админу и перезапускает бота: деплой-значения
    читаются при старте."""
    name = m.store.get(PROMOTED_KEY) or ""
    if name:
        m.store.put(PROMOTED_KEY, "")
    return name


# ── хост: без экземпляра модуля ──────────────────────────────────────────────
# Прежний слой зовёт оба шага и без своего экземпляра (с класса), поэтому они
# берут только порт хоста.

def prune_old_kernel_builds(host: Host) -> None:
    """Скрипт уборки запускает служба хоста. Переезд к этому шагу уже
    состоялся: отказ — предупреждение в журнал, финал идёт дальше."""
    ok, said = host.awg_prune()
    if ok:
        log.info("prune: %s", said)
    else:
        log.warning("prune: прежние сборки не убраны: %s", said[-200:])


def retire_interface(host: Host, name: str) -> None:
    """Опустить и снять с автозагрузки интерфейс, на котором не осталось
    пиров. Конфиг НЕ удаляем: он единственный след прежних параметров, и
    стоит копейки, а понадобиться может при разборе."""
    # оба шага (вниз и с автозагрузки) делает служба хоста одной операцией и доводит оба,
    # даже если первый не вышел; отказ — строка в журнал, финал переезда идёт дальше
    try:
        host.retire(name)
    except HostError as e:
        log.warning("promote: интерфейс %s не погашен (systemctl stop и disable awg-quick@%s): %s",
                    name, name, e)

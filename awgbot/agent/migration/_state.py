"""_state.py — состояние рычага и подготовка второго интерфейса под переезд."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from awgbot.agent.migration._common import IF_CANDIDATES, STATE_KEY, STATE_OFF, STATE_RUNNING, ServiceErrorMigration, log
from awgbot.agent.migration._ports import IfaceFailed, ScriptFailed
from awgbot.agent.migration.model import NO_NAME, SETTINGS

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration


# ── состояние ────────────────────────────────────────────────────────────────

def available(m: Migration) -> bool:
    """Рычаг вообще существует? Нужны ОБА ключа: интерфейс без подсети
    нечем адресовать, подсеть без интерфейса не к чему привязать."""
    return bool(m.p.setup.migration_interface() and m.p.setup.migration_subnet_prefix())


def state(m: Migration) -> str:
    if not m.p.hooks.available():
        return STATE_OFF
    return m.store.get(STATE_KEY) or STATE_OFF


def running(m: Migration) -> bool:
    return state(m) == STATE_RUNNING


# ── подготовка переезда из интерфейса ───────────────────────────────────────
# Прежде второй интерфейс заводили руками в app.yaml, и рычаг появлялся
# только после этого. То есть о самой возможности человек узнавал, лишь
# если уже знал.

def generation_driven(m: Migration) -> bool:
    """Идущий переезд затеян сменой поколения ядра? Такой нельзя ни
    подменить своим, ни догнать следующим обновлением: двойники рождены
    под конкретное поколение, и цель у переезда ровно одна."""
    return m.p.hooks.running() and m.p.generation.target() > m.p.generation.applied()


def blocked_reason(m: Migration) -> str:
    """Почему нельзя затеять переезд по кнопке прямо сейчас. Пустая строка
    — можно."""
    if generation_driven(m):
        return (f"идёт переезд на поколение {m.p.generation.target()}: "
                "он начат сменой ядра и обязан завершиться первым")
    if m.p.hooks.running():
        return "переезд уже идёт"
    if m.p.hooks.available():
        return ("второй интерфейс уже поднят — начни переезд в «🔧 Сервис» "
                "или отмени его")
    return ""


def prepare(m: Migration, port: Optional[int] = None, subnet_prefix: str = "") -> dict[str, str]:
    """Поднять второй интерфейс под переезд и записать ключи в app.yaml.

    Порт и подсеть — то, ради чего переезд и затевают; не названы — берём
    случайный высокий порт и первую свободную подсеть. Константы config
    читаются при старте, поэтому вызывающий обязан перезапустить бота.
    """
    m.p.reserve.refuse_if_away()
    reason = m.p.hooks.blocked_reason()
    if reason:
        raise ServiceErrorMigration(reason.capitalize())
    if port is not None and not (1 <= int(port) <= 65535):
        raise ServiceErrorMigration("порт — число от 1 до 65535")

    conf_dir = m.p.setup.awg_dir()
    names = m.p.host.conf_names(conf_dir)
    busy_ifaces = ({m.p.setup.awg_interface()} | names) if names is not None else {m.p.setup.awg_interface()}
    new_if = next((n for n in IF_CANDIDATES if n not in busy_ifaces), "")
    if not new_if:
        raise ServiceErrorMigration("свободного имени интерфейса не нашлось", why=NO_NAME)
    new_prefix = subnet_prefix or free_subnet_prefix(m)
    if not new_prefix:
        raise ServiceErrorMigration("свободной подсети не нашлось")

    # Скрипт установщика запускает служба хоста (заданием: модуль ядра и systemd — до 180 с):
    # ей идут имя, подсеть и порт, каталог конфигов она знает сама, окружение бота скрипту
    # не достаётся. Здесь — ожидание итога и прежние слова.
    try:
        out = m.p.host.define(new_if, new_prefix, port)
    except ScriptFailed as e:
        raise ServiceErrorMigration("второй интерфейс не поднят:\n"
                                    + "\n".join(str(e).splitlines()[-5:]))
    except IfaceFailed as e:
        raise ServiceErrorMigration(f"второй интерфейс не поднят: {e}")
    got_port = ""
    for line in out.splitlines():
        if line.startswith("LISTEN_PORT="):
            got_port = line.split("=", 1)[1].strip()
    try:
        m.p.setup.set_value("app.awg.migration_interface", new_if)
        m.p.setup.set_value("app.awg.migration_subnet_prefix", new_prefix)
        # как делает установщик: на новом интерфейсе сервер на .1, пул с .2
        if int(m.p.setup.ip_host_start()) < 2:
            m.p.setup.set_value("app.network.ip_host_start", 2)
    except Exception as e:                                # noqa: BLE001
        # Откат шага: интерфейс поднят, а ключей нет — следующая попытка
        # сочла бы имя занятым и подняла бы awg2, оставив этот висеть.
        rollback_prepared(m, new_if, conf_dir)
        raise ServiceErrorMigration(f"ключи переезда не записаны в app.yaml: {e}", why=SETTINGS,
                                    data={"detail": str(e)})
    log.info("переезд: поднят %s (%s.0/24, порт %s)", new_if, new_prefix, got_port)
    return {"iface": new_if, "subnet": f"{new_prefix}.0/24", "port": got_port}


def rollback_prepared(m: Migration, name: str, conf_dir: str) -> None:
    """Опустить только что поднятый интерфейс, снять с автозагрузки и убрать
    его конфиг: он родился этой же подготовкой и без ключей в app.yaml
    никому не нужен, а занятое имя увело бы повтор на следующий номер."""
    m.p.hooks.retire_interface(name)                      # down + disable, отказы — в журнал
    try:
        m.p.host.conf_unlink(conf_dir, name)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("переезд: конфиг %s после отказа записи ключей не убран: %s", name, e)
        return
    log.warning("переезд: %s поднят, но ключи в app.yaml не записались — интерфейс опущен, конфиг убран", name)


def free_subnet_prefix(m: Migration) -> str:
    """Первые три октета подсети, которой нет ни в одном конфиге awg."""
    base = m.p.setup.subnet_prefix() or "10.8.1"
    parts = base.split(".")
    if len(parts) != 3 or not parts[1].isdigit():
        return ""
    used = m.p.host.conf_texts(m.p.setup.awg_dir())
    for step in range(1, 10):
        cand = f"{parts[0]}.{int(parts[1]) + step}.{parts[2]}"
        if f"{cand}." not in used:
            return cand
    return ""

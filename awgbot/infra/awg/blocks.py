"""blocks.py — часть пакета awg (см. __init__): блокировка трафика пира и снятие
прежних ворот SSH (цепочка AWGBOT_SSH, PostUp-страж).

Блокировки исполняет core (`core/fw`): там это набор адресов в своей таблице
nftables, который ставится целиком и одной операцией ядра. Здесь — прежние
функции по одному адресу поверх него: прочитать принятый список, поправить,
отдать следующим поколением. Замок процесса держит «прочитал — поправил —
отдал» одним шагом; если список сдвинул кто-то ещё (`stale`) — шаг повторяется.

Гостевой экземпляр (`config.GUEST`) к core хоста не ходит: его блокировки —
правила в сетевом пространстве зоны (`blocks_zone.py`).
"""
from __future__ import annotations

import threading
from typing import Callable

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError

from . import blocks_zone as zone
from .common import AwgError, refused

# iptables остался только у снятия прежних ворот SSH (ниже). Каждый вызов — с
# ожиданием замка xtables (-w): без него занятый замок — отказ вместо короткого
# ожидания. 5 с — в пределах таймаутов наружу.
_IPT = ["iptables", "-w", "5"]
_LOCK = threading.Lock()                      # «прочитал список — поправил — отдал» — одним шагом на процесс
_MAX_DUPES = 32                               # предел цикла снятия прежней цепочки
_STALE_TRIES = 3                              # столько раз шаг повторяется, если список сдвинули между чтением и записью


# ─────────────────────────────────────────────────────────────────────────────
# Блокировка трафика пира (механика истечения) — через core
# ─────────────────────────────────────────────────────────────────────────────

def _change(what: str, edit: Callable[[set[str]], set[str]]) -> None:
    fw = coreclient.fw()
    with _LOCK:
        try:
            for _ in range(_STALE_TRIES):
                image = fw.drop_get()
                have = {str(a) for a in image.addrs}
                want = edit(set(have))
                if want == have and image.gen > 0:
                    return                    # список уже такой; расхождение ядра с ним core чинит сам
                # поколение 0 — принятого списка у core ещё нет: команда идёт всё равно. Она заставит
                # core принять прежние правила iptables (если те не принялись на старте) — ответ
                # `stale`, и следующий круг правит уже принятый список
                try:
                    fw.drop_put(tuple(sorted(want)), image.gen + 1)
                    return
                except RemoteError as e:
                    if e.name != "stale":
                        raise
        except RemoteError as e:
            raise refused(what, e) from None
    raise AwgError(f"{what}: список блокировок меняется быстрее, чем удаётся его поправить")


def block_ip(ip: str) -> None:
    """Адрес — в список заблокированных. Идемпотентно."""
    if config.GUEST:
        return zone.block_ip(ip)
    pkg._validate_ip(ip)
    _change(f"блокировка {ip}", lambda addrs: addrs | {ip})


def unblock_ip(ip: str) -> None:
    """Адрес — из списка заблокированных. Идемпотентно."""
    if config.GUEST:
        return zone.unblock_ip(ip)
    pkg._validate_ip(ip)
    _change(f"снятие блокировки {ip}", lambda addrs: addrs - {ip})


def blocked_ip_counts() -> dict[str, int]:
    """Адреса, заблокированные в ядре сейчас. Число при адресе осталось от
    правил iptables, где бывали дубли; в наборе адрес один."""
    if config.GUEST:
        return zone.blocked_ip_counts()
    try:
        return {str(a): 1 for a in coreclient.fw().drop_live()}
    except RemoteError as e:
        raise refused("чтение блокировок", e) from None


def blocked_ips() -> set[str]:
    """Все адреса, заблокированные в ядре сейчас."""
    return set(pkg.blocked_ip_counts())


def is_blocked(ip: str) -> bool:
    """Заблокирован ли адрес в ядре сейчас."""
    if config.GUEST:
        return zone.is_blocked(ip)
    pkg._validate_ip(ip)
    return ip in pkg.blocked_ip_counts()


# ─────────────────────────────────────────────────────────────────────────────
# SSH-к-хосту из туннеля — теперь ЕДИНСТВЕННАЯ точка: nft-таблица awg_bot_guard
# (awgbot/infra/nftguard/). Здесь осталось только снятие старых ворот: цепочки
# iptables AWGBOT_SSH с джампами и PostUp-стража в conf интерфейсов. Оба
# слоя дублировали то, что таблица держит с загрузки, и мешали разбору отказов.
# ─────────────────────────────────────────────────────────────────────────────
_LEGACY_SSH_CHAIN = "AWGBOT_SSH"


def gated_ifaces() -> list[str]:
    """Интерфейсы, через которые до хоста дотягивается трафик из туннеля.

    Их два в окне переезда, и оба обязаны фигурировать ВЕЗДЕ, где строится
    SSH-фильтр: и в целях, и в самих правилах. Разойдись эти два списка — и
    получается ровно то, что уже случалось с маркировкой: половина механизма
    знает про переезд, половина нет, а отказ выглядит необъяснимо («у меня
    просто перестал работать SSH»).
    """
    names = [config.AWG_INTERFACE]
    if config.MIGRATION_INTERFACE and config.MIGRATION_INTERFACE not in names:
        names.append(config.MIGRATION_INTERFACE)
    return names




def remove_legacy_ssh_gate() -> bool:
    """Снести прежний пер-пирный фильтр: PostUp-строки с AWGBOT_SSH в conf
    каждого интерфейса и цепочку AWGBOT_SSH с её джампами из INPUT/FORWARD.
    Идемпотентно; True — что-то действительно снято."""
    changed = False
    for iface in pkg.gated_ifaces():
        path = f"{config.AWG_DIR}/{iface}.conf"
        # Чтение и запись — под одним замком, тем же, что у правки пиров: файл один, и пир,
        # добавленный между чтением и записью, иначе был бы затёрт прочитанным раньше текстом
        with pkg.mutation_lock:
            try:
                conf = pkg.read_file(path)
            except AwgError:
                continue                          # интерфейса переезда может не быть
            kept = [ln for ln in conf.splitlines(keepends=True)
                    if not (ln.lstrip().startswith("PostUp") and _LEGACY_SSH_CHAIN in ln)]
            if len(kept) != len(conf.splitlines()):
                with pkg.writing():
                    pkg._backup_conf(iface)
                    pkg.write_file(path, "".join(kept))
                changed = True
    for hook in ("INPUT", "FORWARD"):
        for _ in range(_MAX_DUPES):                # предел: iptables, «снимающий» без конца, не вешает поток
            if pkg._exec([*_IPT, "-D", hook, "-j", _LEGACY_SSH_CHAIN], check=False).returncode != 0:
                break
            changed = True
    if pkg._exec([*_IPT, "-F", _LEGACY_SSH_CHAIN], check=False).returncode == 0:
        pkg._exec([*_IPT, "-X", _LEGACY_SSH_CHAIN], check=False)
        changed = True
    return changed

"""blocks_zone.py — часть пакета awg (см. __init__): блокировки гостевого
экземпляра — набором nftables в его собственном сетевом пространстве.

Гостевой экземпляр (резерв: бот второй стороны в зоне) живёт в пространстве
зоны: трафик его пользователей через пересылку хоста не идёт, и таблица core
хоста его не касается. К core хоста гость не ходит вовсе: его список лёг бы в
список блокировок самого хоста, а сверка гостя сняла бы блокировки хоста
(`blocks.py` выбирает путь по `config.GUEST`).

Блокировки гостя — та же таблица, что core ставит на хосте (`inet
awg_bot_drop`: набор адресов и одно правило), тем же текстом и так же целиком
одной операцией ядра, только в пространстве зоны и своими руками. Отдельная
таблица, а не таблица зоны: ту зона пересобирает целиком.

Прежде блокировки гостя были правилами iptables (`-s адрес/32 -j DROP` в
FORWARD) — единственным, что в зоне на нём держалось. После обновления они ещё
стоят в ядре зоны: при первом обращении их адреса принимаются в набор, и
только потом правила снимаются — окна без блокировок нет.
"""
from __future__ import annotations

import ipaddress
import json
import re
import threading

from awgbot.core.fw.drop import FAMILY, SET, TABLE, canonical, render
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.infra import zonexec

from .common import AwgError
from .seam import ZONE

_NFT = ["nft"]
# iptables остался только ради снятия прежних правил; -w — ожидание замка xtables
_IPT = ["iptables", "-w", "5"]
_RUN_S = 15                                   # срок каждой команды блокировок зоны
_LEGACY = re.compile(r"-A FORWARD -s (\d{1,3}(?:\.\d{1,3}){3})/32 -j DROP")
_MAX_DUPES = 32                               # предел цикла снятия: больше дублей одного прежнего правила не бывает
# «Прочитал набор — поправил — поставил» — одним шагом: два потока иначе теряли бы адрес друг друга
_LOCK = threading.Lock()
_moved = False                                # прежние правила iptables этой жизнью процесса уже приняты и сняты


def _live() -> set[str]:
    """Адреса набора в ядре зоны; таблицы нет — не заблокирован никто."""
    proc = zonexec.run([*_NFT, "-j", "list", "set", FAMILY, TABLE, SET], timeout=_RUN_S, errors=ZONE)
    if proc.returncode != 0:
        return set()
    try:
        sets = [item["set"].get("elem", []) for item in json.loads(proc.stdout or b"{}")["nftables"] if "set" in item]
        return {e for elems in sets for e in elems if isinstance(e, str)}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AwgError("набор блокировок зоны не читается: nft ответил не по форме") from None


def _put(addrs: set[str]) -> None:
    """Набор — целиком, одной операцией ядра."""
    zonexec.run([*_NFT, "-f", "-"], stdin=render(canonical(sorted(addrs))).encode("ascii"), timeout=_RUN_S,
                check=True, errors=ZONE)


def _legacy() -> list[str] | None:
    """Адреса прежних правил iptables зоны. Нет iptables — нет и правил; цепочка
    не прочиталась (замок xtables занят) — `None`: попробовать ещё раз."""
    try:
        proc = zonexec.run([*_IPT, "-S", "FORWARD"], timeout=_RUN_S, errors=ZONE)
    except AwgError:
        return []
    if proc.returncode != 0:
        return None
    lines = (proc.stdout or b"").decode(errors="replace").splitlines()
    found = (_LEGACY.fullmatch(line.strip()) for line in lines)
    return list(dict.fromkeys(m.group(1) for m in found if m is not None and _is_addr(m.group(1))))


def _is_addr(text: str) -> bool:
    """Адрес ли это: правило с негодным адресом (`999.1.1.1`) — чужое, в набор оно не годится."""
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True


def _move_legacy() -> None:
    """Прежние правила iptables — в набор, затем прочь. Раз за жизнь процесса;
    зовётся под `_LOCK`. Набор не встал — правила остаются, попытка повторится."""
    global _moved
    if _moved:
        return
    old = _legacy()
    if old is None:
        return                                    # не прочитали — прежние правила не принятыми считать нельзя
    if old:
        _put(_live() | set(old))                  # сначала набор — потом снятие: окна без блокировок нет
        for addr in old:
            for _ in range(_MAX_DUPES):
                gone = zonexec.run([*_IPT, "-D", "FORWARD", "-s", f"{addr}/32", "-j", "DROP"], timeout=_RUN_S,
                                   errors=ZONE)
                if gone.returncode != 0:
                    break
    _moved = True


def block_ip(ip: str) -> None:
    """Адрес — в набор заблокированных. Идемпотентно."""
    pkg._validate_ip(ip)
    with _LOCK:
        _move_legacy()
        have = _live()
        if ip not in have:
            _put(have | {ip})


def unblock_ip(ip: str) -> None:
    """Адрес — из набора заблокированных. Идемпотентно."""
    pkg._validate_ip(ip)
    with _LOCK:
        _move_legacy()
        have = _live()
        if ip in have:
            _put(have - {ip})


def blocked_ip_counts() -> dict[str, int]:
    """Адреса, заблокированные в ядре зоны. Число при адресе осталось от правил
    iptables, где бывали дубли; в наборе адрес один."""
    with _LOCK:
        _move_legacy()
        return {addr: 1 for addr in _live()}


def blocked_ips() -> set[str]:
    return set(pkg.blocked_ip_counts())


def is_blocked(ip: str) -> bool:
    pkg._validate_ip(ip)
    return ip in pkg.blocked_ip_counts()

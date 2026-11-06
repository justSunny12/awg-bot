"""blocks_zone.py — часть пакета awg (см. __init__): блокировки гостевого
экземпляра — правилами iptables в его собственном сетевом пространстве.

Гостевой экземпляр (резерв: бот второй стороны в зоне) живёт в пространстве
зоны: трафик его пользователей через пересылку хоста не идёт, и таблица core
хоста его не касается. Его блокировки — правила `-s адрес/32 -j DROP` в
FORWARD пространства зоны, как и прежде. К core хоста гость не ходит вовсе:
его список лёг бы в список блокировок самого хоста, а сверка гостя сняла бы
блокировки хоста (`blocks.py` выбирает путь по `config.GUEST`).
"""
from __future__ import annotations

import threading

from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from .common import AwgError

# Каждый вызов iptables — с ожиданием замка xtables (-w): монитор, сверка и
# обработчики зовут его из разных потоков, и без -w занятый замок (второй
# iptables, nft, awg-quick) — это отказ «Another app is currently holding the
# xtables lock» вместо короткого ожидания. 5 с — в пределах таймаутов наружу.
_IPT = ["iptables", "-w", "5"]
# Проверка «есть ли правило» и само правило — не атомарны: два потока видели
# «нет» и ставили два DROP, а снятие убирало один — адрес оставался
# заблокированным. Замок на обе операции закрывает окно внутри процесса.
_LOCK = threading.Lock()
_MAX_DUPES = 32                               # предел цикла снятия: больше дублей одного адреса не бывает


def block_ip(ip: str) -> None:
    """DROP в НАЧАЛО FORWARD (перед широким ACCEPT). Идемпотентно."""
    pkg._validate_ip(ip)
    with _LOCK:
        if pkg.is_blocked(ip):
            return
        pkg._exec([*_IPT, "-I", "FORWARD", "1", "-s", f"{ip}/32", "-j", "DROP"])


def unblock_ip(ip: str) -> None:
    """Снимает DROP — все экземпляры, не один: дубли прежних гонок или ручного
    iptables иначе оставляли адрес заблокированным после «разблокировки».
    Идемпотентно."""
    pkg._validate_ip(ip)
    with _LOCK:
        for _ in range(_MAX_DUPES):
            if not pkg.is_blocked(ip):
                return
            pkg._exec([*_IPT, "-D", "FORWARD", "-s", f"{ip}/32", "-j", "DROP"])
    raise AwgError(f"DROP {ip} не снимается: правило возвращается")


def blocked_ip_counts() -> dict[str, int]:
    """Адреса с DROP в FORWARD и число правил на каждый — одним `iptables -S`.
    Больше одного — дубль, который сверка снимает."""
    proc = pkg._exec([*_IPT, "-S", "FORWARD"], check=False)
    out: dict[str, int] = {}
    for line in (proc.stdout or b"").decode(errors="replace").splitlines():
        parts = line.split()
        if "-s" in parts and "DROP" in parts:
            src = parts[parts.index("-s") + 1].split("/")[0]
            out[src] = out.get(src, 0) + 1
    return out


def blocked_ips() -> set[str]:
    """Все адреса с DROP в FORWARD — одним `iptables -S`, а не -C на каждый."""
    return set(pkg.blocked_ip_counts())


def is_blocked(ip: str) -> bool:
    """iptables -C FORWARD ... — код 0 = правило есть."""
    pkg._validate_ip(ip)
    proc = pkg._exec([*_IPT, "-C", "FORWARD", "-s", f"{ip}/32", "-j", "DROP"],
                 check=False)
    return proc.returncode == 0

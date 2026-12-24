"""ss53.py — слушатели UDP :53 из строк `ss -Hlnup 'sport = :53'`: одно правило разбора у привязки резолвера
сервера (`core/dns/bind.py`) и шлюза (`core/lan/bind.py`).

У сокета бывает несколько владельцев (дети dnsmasq наследуют сокеты), и главный процесс может стоять в строке `ss`
не первым — в счёт все pid строки; `%интерфейс` у адреса снимается; `*` — все адреса обоих семейств (`0.0.0.0`);
IPv6 и адреса системного резолвера — мимо. Что из слушателей своё и как сводить повторы — решает вызывающий.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Iterator

from awgbot.proto.types import Addr4

ALL: Final = "0.0.0.0"
# системный резолвер (systemd-resolved) на своих адресах петли адресам своего резолвера не мешает
SYSTEM: Final = frozenset({"127.0.0.53", "127.0.0.54"})
_PID: Final = re.compile(r"pid=(\d+)")
_NAME: Final = re.compile(r'\(\("([^"]*)"')
_PROC: Final = re.compile(r"[A-Za-z0-9._@:+-]+")


def listeners53(out: str, proc: int) -> Iterator[tuple[Addr4, str | None, tuple[int, ...]]]:
    """Слушатели по строкам вывода, в их порядке: адрес, имя первого процесса строки (не по форме или длиннее
    `proc` знаков — `None`), pid строки без повторов в порядке строки."""
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 4 or not cols[3].endswith(":53"):
            continue
        loc = cols[3][:-3].split("%", 1)[0]
        if loc == "*":
            loc = ALL
        try:
            ipaddress.IPv4Address(loc)
        except ValueError:
            continue
        if loc in SYSTEM:
            continue
        m = _NAME.search(line)
        name = m.group(1) if m is not None and len(m.group(1)) <= proc and _PROC.fullmatch(m.group(1)) else None
        yield Addr4(loc), name, tuple(dict.fromkeys(int(p) for p in _PID.findall(line)))


__all__ = ["ALL", "SYSTEM", "listeners53"]

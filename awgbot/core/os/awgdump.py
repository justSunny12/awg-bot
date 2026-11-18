"""awgdump.py — разбор `awg show <интерфейс> dump`.

Первая строка — сам интерфейс, дальше по строке на пира, поля через табуляцию:
    полная:   ключ, общий ключ, откуда, разрешённые адреса, рукопожатие, принято, отправлено, поддержание
    краткая:  ключ, общий ключ, (none), разрешённые адреса, поддержание      — пир не подключался
Общий ключ пира из вывода не берётся: наружу служба хоста его не отдаёт.
"""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.core.iface.model import PeerState
from awgbot.proto.types import Bytes, Net4, WgKey

ENDPOINT: Final = 64                 # знаков адреса второй стороны в ответе (предел договора)


def _nets(field: str) -> tuple[Net4, ...]:
    """Разрешённые адреса: только IPv4 (другого в продукте нет), как их назвало ядро."""
    out: list[Net4] = []
    for item in field.split(","):
        try:
            net = ipaddress.ip_network(item.strip(), strict=True)
        except ValueError:
            continue                                             # «(none)», IPv6, мусор
        if net.version == 4:
            out.append(Net4(str(net)))
    return tuple(out)


def _count(field: str) -> int:
    return int(field) if field.isascii() and field.isdigit() else 0


def parse(text: str) -> tuple[PeerState, ...]:
    peers: list[PeerState] = []
    for line in [ln for ln in text.splitlines() if ln.strip()][1:]:
        f = line.split("\t")
        if len(f) < 4:
            continue
        full = len(f) >= 7 and f[4].isascii() and f[4].isdigit()
        keep = f[7] if full and len(f) > 7 else (f[4] if not full and len(f) > 4 else "")
        peers.append(PeerState(
            pub=WgKey(f[0]),
            endpoint=f[2][:ENDPOINT] if f[2] and f[2] != "(none)" else None,
            allowed=_nets(f[3]),
            handshake=(int(f[4]) or None) if full else None,
            rx=Bytes(_count(f[5]) if full else 0),
            tx=Bytes(_count(f[6]) if full else 0),
            keepalive=_count(keep) or None,
        ))
    return tuple(peers)

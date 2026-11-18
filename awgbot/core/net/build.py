"""build.py — сборка модуля net: сокеты в пространствах зондов и зоны и привязанные к интерфейсу."""
from __future__ import annotations

from awgbot.core.net import api
from awgbot.core.net.ops import Net
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("net", api.Api, Net(base.host, quo_ns=base.paths.quo_ns, zone_ns=base.paths.zone_ns))

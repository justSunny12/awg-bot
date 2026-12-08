"""build.py — сборка модуля net: сокеты, привязанные к интерфейсу."""
from __future__ import annotations

from awgbot.core.net import api
from awgbot.core.net.ops import Net
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("net", api.Api, Net(base.host), served=api.SERVED)

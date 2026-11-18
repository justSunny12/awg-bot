"""build.py — сборка модуля unit: юниты из перечня договора и адаптер части бота."""
from __future__ import annotations

from awgbot.core.os.base import Base, Built
from awgbot.core.unit import api
from awgbot.core.unit.ops import Units


def build(base: Base) -> Built:
    return Built("unit", api.Api, Units(base.host, bot_conf=base.paths.bot_conf))

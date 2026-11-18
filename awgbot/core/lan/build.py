"""build.py — сборка модуля lan: помощники локальной сети шлюза над `base.host`, задания — в
`base.jobs` (сборка без заданий отвечает на правку `unavailable{why: jobs}`). Шагов жизни нет."""
from __future__ import annotations

from awgbot.core.lan import api
from awgbot.core.lan.ops import Lan
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    return Built("lan", api.Api, Lan(base.host, base.jobs))

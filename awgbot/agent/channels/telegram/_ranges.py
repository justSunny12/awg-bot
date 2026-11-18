"""_ranges.py — сети Telegram, которые модуль знает сам.

`CORE` — документированные диапазоны Bot API, с которых Telegram доставляет сообщения на адрес
приёма: ядро пула, всегда. `OUT` — куда интерфейс ходит сам (Bot API): набор выхода агентов шлюзов
из зоны резерва; это не пул источников приёма.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Net4

CORE: Final = (Net4("149.154.160.0/20"), Net4("91.108.4.0/22"))
OUT: Final = (Net4("91.108.4.0/22"), Net4("91.108.8.0/22"), Net4("91.108.12.0/22"), Net4("91.108.16.0/22"),
              Net4("91.108.20.0/22"), Net4("91.108.56.0/22"), Net4("149.154.160.0/20"), Net4("185.76.151.0/24"))
LEARNED_MIN_PREFIX: Final = 12          # шире /12 не учим

__all__ = ["CORE", "LEARNED_MIN_PREFIX", "OUT"]

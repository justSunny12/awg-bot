"""terms.py — данные, общие кнопкам раздела."""
from __future__ import annotations

from typing import Final

from awgbot.bot.callbacks import BroadcastCB

HERE: Final = BroadcastCB(action="targets")      # экран отметок как есть: путь, листание, «Отмена» черновика

__all__ = ["HERE"]

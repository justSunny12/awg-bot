"""blocks.py — слова отказов модуля блокировок: ручная блокировка устройства администратором.

Устройство в слоте шлюза не блокируется — те же слова, что говорил прежний слой (и что говорят
передача и выдача конфига такого устройства).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.bot.texts.refusals.devices import GATEWAY_LOCKED

WORDS: Final[Mapping[tuple[str, str], str]] = {
    ("blocks.device_block", "gateway"): GATEWAY_LOCKED,
}

__all__ = ["WORDS"]

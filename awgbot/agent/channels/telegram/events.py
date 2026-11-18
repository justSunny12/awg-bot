"""events.py — что выпускает модуль channels.telegram: события пула адресов Telegram и сигнал
интерфейсам о смене желаемого Telegram."""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.kernel.events import Ack
from awgbot.proto.events import (evt_channel_pool_core_lost, evt_channel_pool_ok, evt_channel_pool_stale,
                                 sig_telegram_want_changed)

EMITS: Final = (evt_channel_pool_core_lost, evt_channel_pool_ok, evt_channel_pool_stale, sig_telegram_want_changed)
ACKS: Final[Mapping[str, Ack]] = {}
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]

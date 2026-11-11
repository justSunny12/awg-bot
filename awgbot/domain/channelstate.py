"""channelstate — что знают о канале линка сессия и байты по слоту, переехало в
`awgbot/common/gwchan/channelstate.py` (его читают обе стороны канала, а новым
частям `domain` недоступен). Здесь — прежнее имя для импортов прежнего процесса
и тестов: те же объекты, не копии; уйдёт вместе с `domain/`."""
from __future__ import annotations

from awgbot.common.gwchan.channelstate import ChannelState, ChannelTraffic

__all__ = ["ChannelState", "ChannelTraffic"]

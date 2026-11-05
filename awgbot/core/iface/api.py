"""api.py — договор модуля iface: команды core об интерфейсах AWG."""
from __future__ import annotations

from typing import Protocol

from awgbot.core.iface.model import PeerState
from awgbot.proto.ops import read
from awgbot.proto.types import IfName


class Api(Protocol):
    @read
    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        """Пиры интерфейса со слов ядра: рукопожатия и счётчики. Счётчики живут
        в ядре по интерфейсам — опрос одного не видит пиров другого."""

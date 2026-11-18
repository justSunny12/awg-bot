"""events.py — что выпускает модуль settings: событие о значении файла, которое не принято, и
сигнал интерфейсам о принятом изменении."""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.kernel.events import Ack
from awgbot.proto.events import evt_service_settings_refused, sig_settings_changed

EMITS: Final = (evt_service_settings_refused, sig_settings_changed)
ACKS: Final[Mapping[str, Ack]] = {}
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]

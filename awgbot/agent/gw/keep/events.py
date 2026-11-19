"""events.py — что выпускает модуль gw.keep: блок того же устройства с сервера встал молча (группы и дата копии) или
не встал (причина `model.NotReturned`, текст системы — отдельно). Действий «после доставки» и отметок «один раз»
нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_backup_gateway_settings_not_returned, evt_backup_gateway_settings_returned

EMITS: Final = (evt_backup_gateway_settings_returned, evt_backup_gateway_settings_not_returned)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]

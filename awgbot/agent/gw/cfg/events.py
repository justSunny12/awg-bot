"""events.py — что выпускает модуль gw.cfg: итог документа и отказ его проверки, итоги
аплинка вне документа (постановка тактом и её отказ, откат прерванной или отложенной транзакции и его неудача).

Отметок «один раз» нет.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_gateway_cfg_applied, evt_gateway_cfg_rejected,
                                 evt_gateway_uplink_apply_failed, evt_gateway_uplink_emergency_applied,
                                 evt_gateway_uplink_rollback_failed, evt_gateway_uplink_rolled_back)

EMITS: Final = (evt_gateway_cfg_applied, evt_gateway_cfg_rejected,
                evt_gateway_uplink_apply_failed, evt_gateway_uplink_emergency_applied,
                evt_gateway_uplink_rolled_back, evt_gateway_uplink_rollback_failed)
ONCE: Final[frozenset[str]] = frozenset()


__all__ = ["EMITS", "ONCE"]

"""events.py — что выпускает модуль gw.cfg: итог документа и отказ его проверки, «бот на новом токене», итоги
аплинка вне документа (аварийная постановка и её отказ, откат прерванной или отложенной транзакции и его неудача).

Действие «после доставки» `gw.cfg.token_note_shown`: событие о новом боте показано — отметка `token_note` прочь и
вопросы, которые прежний бот показывал, — заново новому (`gw.ask.announce(again=True)`). Отметок «один раз» нет.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.kernel.events import Ack, Row
from awgbot.proto.events import (evt_gateway_bot_token_switched, evt_gateway_cfg_applied, evt_gateway_cfg_rejected,
                                 evt_gateway_uplink_apply_failed, evt_gateway_uplink_emergency_applied,
                                 evt_gateway_uplink_rollback_failed, evt_gateway_uplink_rolled_back)

EMITS: Final = (evt_gateway_cfg_applied, evt_gateway_cfg_rejected, evt_gateway_bot_token_switched,
                evt_gateway_uplink_apply_failed, evt_gateway_uplink_emergency_applied,
                evt_gateway_uplink_rolled_back, evt_gateway_uplink_rollback_failed)
TOKEN_NOTE_SHOWN: Final = "gw.cfg.token_note_shown"
ACKS: Final = frozenset({TOKEN_NOTE_SHOWN})
ONCE: Final[frozenset[str]] = frozenset()


def acks(shown: Callable[[], None]) -> Mapping[str, Ack]:
    def run(row: Row) -> None:
        shown()

    return {TOKEN_NOTE_SHOWN: Ack(run)}


__all__ = ["ACKS", "EMITS", "ONCE", "TOKEN_NOTE_SHOWN", "acks"]

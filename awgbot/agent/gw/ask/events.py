"""events.py — что выпускает модуль gw.ask: вопрос ждёт ответа на шлюзе и вопрос снят (обе записи — в нити раздела
`gateway_question:{section}`, ключ обновляемого сообщения `q:{section}`). Действий «после доставки» и отметок «один
раз» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_question_closed, evt_gateway_question_pending

EMITS: Final = (evt_gateway_question_closed, evt_gateway_question_pending)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]

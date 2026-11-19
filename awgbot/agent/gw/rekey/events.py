"""events.py — что выпускает модуль gw.rekey: итоги перехода ключей линка, о котором человек знал (с вопросом):
заменён более новым, отозван сервером или снят за сроком, новые ключи не поднялись, линк на новых ключах. Все — с
ключом обновляемого сообщения `q:link` и концом нити (бот правит сообщение приглашения). Переход без вопроса
(`auto`) человеку итогов не говорит — только строки журнала. Действий «после доставки» и отметок «уже сказано»
нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_gateway_link_keys_failed, evt_gateway_link_keys_superseded,
                                 evt_gateway_link_keys_switched, evt_gateway_link_keys_withdrawn)

SUPERSEDED: Final = evt_gateway_link_keys_superseded
WITHDRAWN: Final = evt_gateway_link_keys_withdrawn      # варианты `cancelled`, `expired`
FAILED: Final = evt_gateway_link_keys_failed
SWITCHED: Final = evt_gateway_link_keys_switched

EMITS: Final = (FAILED, SUPERSEDED, SWITCHED, WITHDRAWN)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "FAILED", "ONCE", "SUPERSEDED", "SWITCHED", "WITHDRAWN"]

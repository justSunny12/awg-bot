"""events.py — что выпускает модуль gw.upd: обновление по команде сервера не удалось (вариант — почему пришла
команда: ход набора, догон с повтором, последний догон), откат набора по команде сервера. «Обновился» выпускает шаг
старта `updates`. Действий «после доставки» и отметок «уже сказано» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import evt_gateway_reverted, evt_gateway_update_failed

FAILED: Final = evt_gateway_update_failed       # варианты `fleet`, `retry`, `final`
REVERTED: Final = evt_gateway_reverted

EMITS: Final = (FAILED, REVERTED)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "FAILED", "ONCE", "REVERTED"]

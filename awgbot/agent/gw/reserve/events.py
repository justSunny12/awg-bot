"""events.py — что выпускает gw.reserve: пользователи переехали на резерв (`dead` — свой сервер не виден, письмом сразу;
`seen` — без звука), переезд на резерв не состоялся после отданной точки, бот шлюза на связи через резерв; сигнал
«путь бота к Telegram сменился». Действий «после доставки» и отметок «один раз» каталога нет: «один раз на номер
переезда» и «один раз на эпизод обхода» — свои отметки хода (`progress.moved_told`, `tgvia`), конец условия снимает
нить."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_gateway_reserve_move_failed, evt_gateway_tg_via_reserve,
                                 evt_gateway_users_moved_to_reserve, sig_gateway_tg_path)

EMITS: Final = (evt_gateway_users_moved_to_reserve, evt_gateway_reserve_move_failed, evt_gateway_tg_via_reserve,
                sig_gateway_tg_path)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final[frozenset[str]] = frozenset()

__all__ = ["ACKS", "EMITS", "ONCE"]

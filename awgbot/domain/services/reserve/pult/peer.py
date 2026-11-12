"""peer.py — часть пакета pult (см. __init__): сторона резерва (у меня пользователи
основы, её бот — гостем в зоне).

Тело — в модуле агента `awgbot.agent.channels.telegram.pult.peer`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.pult import peer as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
})
_wire.late(_m, {
    'rp': ('awgbot.domain.notices', 'reserve_pult'),
})
_m.ReservePultPeerMixin = _wire.mixin('ReservePultPeerMixin', _m, '',
    methods=(
        'reserve_pult_hold_why', 'reserve_pult_back_in', 'reserve_pult_seen_notes',
    ),
)
sys.modules[__name__] = _m

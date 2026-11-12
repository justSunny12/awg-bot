"""floor.py — часть пакета reserve (см. __init__): вторая сторона пары без новой
формы канала.

Тело — в модуле агента `awgbot.agent.reserve.pair.floor`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import floor as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReservePairFloorMixin = _wire.mixin('ReservePairFloorMixin', _m, '',
    methods=(
        'reserve_peer_below_floor', 'reserve_hello_caps_in', 'reserve_pkg_in_bare', 'reserve_pkg_in_named',
        'reserve_below_floor_refusal',
    ),
)
sys.modules[__name__] = _m

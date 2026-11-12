"""unpair.py — часть пакета reserve (см. __init__): удаление пары.

Тело — в модуле агента `awgbot.agent.reserve.pair.unpair`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import unpair as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'access_cache': ('awgbot.agent', 'access_cache'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveUnpairMixin = _wire.mixin('ReserveUnpairMixin', _m, '',
    methods=(
        'reserve_unpair_check', '_unpair_zone', 'reserve_unpair',
    ),
)
sys.modules[__name__] = _m

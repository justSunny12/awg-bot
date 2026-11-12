"""outbound_take.py — часть пакета reserve (см. __init__): «мои пользователи» — чем
забирать канал Telegram и когда сказать человеку, что забрать не выходит.

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_take`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_take as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveTakeMixin = _wire.mixin('ReserveTakeMixin', _m, '',
    methods=(
        'reserve_tg_epoch', 'reserve_tg_take_plan', 'reserve_tg_take_stuck',
    ),
)
sys.modules[__name__] = _m

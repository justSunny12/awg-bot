"""outbound_forced.py — часть пакета reserve (см. __init__): «мои пользователи» —
срок шага переезда кнопкой, а бот уже у гостя принудительным захватом (вынесено
из outbound).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_forced`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_forced as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveForcedTakeMixin = _wire.mixin('ReserveForcedTakeMixin', _m, '',
    methods=(
        '_leaving_forced', '_leaving_to_away_forced',
    ),
)
sys.modules[__name__] = _m

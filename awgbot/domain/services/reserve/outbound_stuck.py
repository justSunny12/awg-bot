"""outbound_stuck.py — часть пакета reserve (см. __init__): «мои пользователи» —
зависший вебхук резерва (вынесено из outbound).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_stuck`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_stuck as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveStuckMixin = _wire.mixin('ReserveStuckMixin', _m, '',
    methods=(
        '_webhook_stuck', 'reserve_stuck_home', '_forced_record_fix',
    ),
)
sys.modules[__name__] = _m

"""rfzone.py — часть пакета reserve (см. __init__): РФ-доступ пользователей основы в
гостевой зоне — сторона гостя и слово резерва.

Тело — в модуле агента `awgbot.agent.reserve.zone.rfzone`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.zone import rfzone as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'models': ('awgbot.agent', 'models'),
})
_wire.late(_m, {
    'routing': ('awgbot.infra', 'routing'),
})
_m.ReserveRfZoneMixin = _wire.mixin('ReserveRfZoneMixin', _m, '',
    methods=(
        'guest_rf_spare', '_slot_route_via', '_spare_verdict', '_rt_spare_yields',
        'reserve_rf_via_view',
    ),
    statics=(
        'rt_is_spare',
    ),
)
sys.modules[__name__] = _m

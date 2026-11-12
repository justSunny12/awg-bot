"""primary.py — часть пакета pult (см. __init__): сторона основы.

Тело — в модуле агента `awgbot.agent.channels.telegram.pult.primary`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.pult import primary as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'FORCE_HOOK_ERR_S': ('awgbot.domain.services.reserve.outbound_return', 'FORCE_HOOK_ERR_S'),
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rp': ('awgbot.domain.notices', 'reserve_pult'),
})
_m.ReservePultPrimaryMixin = _wire.mixin('ReservePultPrimaryMixin', _m, '',
    methods=(
        'reserve_pult_on', 'reserve_pult_st', '_pult_link_silent', '_tick_pult',
        'reserve_pult_probe_in', 'reserve_pult_taken', 'reserve_pult_webhook_back', '_pult_giving',
        'reserve_pult_give_check', 'reserve_pult_give', 'reserve_pult_view',
    ),
)
sys.modules[__name__] = _m

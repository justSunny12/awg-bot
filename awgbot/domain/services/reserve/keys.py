"""keys.py — часть пакета reserve (см. __init__): `K`, `M`, поколения и аварийный
код на стороне основы.

Тело — в модуле агента `awgbot.agent.reserve.pair.keys`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import keys as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'seal': ('awgbot.util.rsvpkg', 'seal'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveKeysMixin = _wire.mixin('ReserveKeysMixin', _m, '',
    methods=(
        'reserve_keys', 'reserve_keys_init', 'reserve_keys_ensure', 'reserve_new_generation',
        '_reserve_after_gateway_change', 'reserve_code_notify_pending', 'reserve_code_notify_clear',
        'reserve_new_k', 'reserve_mark_compromised', 'reserve_compromised',
        'reserve_keys_after_foreign_open', 'reserve_exposed_in', 'reserve_compromised_settle',
        'reserve_exposed_mark', 'reserve_exposed_st_part', 'reserve_code', 'reserve_code_shown',
        'reserve_m', 'reserve_k',
    ),
)
sys.modules[__name__] = _m

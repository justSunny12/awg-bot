"""c9.py — часть пакета journal (см. __init__): «вернуть без резерва» (С9) —
правки бота на резерве хвостом.

Тело — в модуле агента `awgbot.agent.reserve.journal.c9`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import c9 as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'event': ('awgbot.util.rsvjrn', 'event'),
})
_m.ReserveC9Mixin = _wire.mixin('ReserveC9Mixin', _m, '',
    methods=(
        'reserve_c9_arm', 'reserve_c9_start', 'reserve_c9_st_part', '_c9_home_without_lever',
        'reserve_c9_settle', 'reserve_c9_none_in', 'reserve_disk_waiting', 'reserve_c9_tail_in',
        'reserve_c9_notes', '_c9_summary_notes', '_c9_prev_notes', 'reserve_c9_prev_take',
    ),
)
sys.modules[__name__] = _m

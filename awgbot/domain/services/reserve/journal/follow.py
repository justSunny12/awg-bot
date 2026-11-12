"""follow.py — часть пакета journal (см. __init__): основа в следовании.

Тело — в модуле агента `awgbot.agent.reserve.journal.follow`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import follow as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'AWAY_REFUSED': ('awgbot.domain.services.reserve.away', 'AWAY_REFUSED'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'event': ('awgbot.util.rsvjrn', 'event'),
    'rsvjrn': ('awgbot.util', 'rsvjrn'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveFollowMixin = _wire.mixin('ReserveFollowMixin', _m, '',
    methods=(
        'reserve_holder_blocks_in', '_holder_is_peer', 'reserve_holder_blocks',
        'reserve_monthly_defer', 'reserve_monthly_settle', 'reserve_follow_halt', 'reserve_follow_clear',
        '_follow_jev_in',
        '_follow_jcnt_in', '_follow_watch', '_follow_after', '_follow_peer', '_follow_lag', '_follow_fresh_at',
        'reserve_follow_view', 'reserve_follow_lag_tick', 'reserve_refusal',
    ),
    statics=(
        '_rebound', '_follow_peer_gone',
    ),
    consts=(
        'FOLLOW_LAG_S',
    ),
)
sys.modules[__name__] = _m

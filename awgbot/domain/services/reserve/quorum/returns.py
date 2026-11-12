"""returns.py — часть пакета quorum (см. __init__): возвраты по кворуму.

Тело — в модуле агента `awgbot.agent.reserve.quorum.returns`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import returns as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Candidate': ('awgbot.util.quorum.candidate', 'Candidate'),
    'Info': ('awgbot.util.quorum.probe', 'Info'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveQuorumReturnsMixin = _wire.mixin('ReserveQuorumReturnsMixin', _m, '',
    methods=(
        'reserve_quorum_q2', 'reserve_quorum_healthy', '_quorum_back_setup',
        'reserve_quorum_back_tick', '_quorum_to_own_gw', '_quorum_force_return',
        'reserve_quorum_back_view', 'reserve_quorum_correlation',
    ),
    props=(
        '_qback',
    ),
)
sys.modules[__name__] = _m

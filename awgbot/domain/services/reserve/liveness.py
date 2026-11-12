"""liveness.py — часть пакета reserve (см. __init__): живость линка пары —
пропуски keepalive и проба по подозрению.

Тело — в модуле агента `awgbot.agent.reserve.session.liveness`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.session import liveness as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'coreclient': ('awgbot.infra', 'coreclient'),
})
_m.ReserveLivenessMixin = _wire.mixin('ReserveLivenessMixin', _m, '',
    methods=(
        '_pair_rx', 'reserve_liveness_tick', '_liveness_up', 'reserve_liveness_word',
        'reserve_pong_in', 'reserve_ping_nonce', 'reserve_peer_seen', 'reserve_down_since',
    ),
    props=(
        '_lv',
    ),
)
sys.modules[__name__] = _m

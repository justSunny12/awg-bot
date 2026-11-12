"""tick.py — часть пакета quorum (см. __init__): такт кворума и план сокетов для
runtime/quorum (основной бот дома и гость).

Тело — в модуле агента `awgbot.agent.reserve.quorum.tick`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import tick as _m
from awgbot.domain.services.reserve import _wire

_m.ReserveQuorumTickMixin = _wire.mixin('ReserveQuorumTickMixin', _m, '',
    methods=(
        'quorum_runtime_plan', 'quorum_probe_in', 'quorum_reply_in', 'quorum_probe_unsent',
        'quorum_tick', '_quorum_tick_below_floor',
    ),
)
sys.modules[__name__] = _m

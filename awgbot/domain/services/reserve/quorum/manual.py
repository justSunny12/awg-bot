"""manual.py — часть пакета quorum (см. __init__): решение кандидата, которое не
исполняется из-за DNS-записи второй стороны «вручную».

Тело — в модуле агента `awgbot.agent.reserve.quorum.manual`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import manual as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Candidate': ('awgbot.util.quorum.candidate', 'Candidate'),
})
_wire.late(_m, {
    'rq': ('awgbot.domain.notices', 'reserve_quorum'),
})
_m.ReserveQuorumManualMixin = _wire.mixin('ReserveQuorumManualMixin', _m, '',
    methods=(
        '_quorum_take_blocked', '_quorum_manual_settle', '_quorum_episode_settle', '_quorum_auto_block_settle',
    ),
)
sys.modules[__name__] = _m

"""pledges.py — часть пакета quorum (см. __init__): снятие обязательства «нет»
у голосующего, который снова видит лидера, когда кандидат ничего не решает.

Тело — в модуле агента `awgbot.agent.reserve.quorum.pledges`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import pledges as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Candidate': ('awgbot.util.quorum.candidate', 'Candidate'),
})
_m.ReserveQuorumPledgesMixin = _wire.mixin('ReserveQuorumPledgesMixin', _m, '',
    methods=(
        '_quorum_seen_again', '_quorum_back_seen_again',
    ),
)
sys.modules[__name__] = _m

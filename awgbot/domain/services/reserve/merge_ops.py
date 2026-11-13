"""merge_ops.py — часть пакета reserve (см. __init__): слияние реплики при возврате
пользователей — выделено из outbound (автомат там, здесь — работа с базами).

Тело — в модуле агента `awgbot.agent.reserve.package.merge_ops`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.package import merge_ops as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'seal': ('awgbot.util.rsvpkg', 'seal'),
})
_wire.late(_m, {
    'Database': ('awgbot.infra.db', 'Database'),
    'awg': ('awgbot.infra', 'awg'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveMergeOpsMixin = _wire.mixin('ReserveMergeOpsMixin', _m, '',
    methods=(
        '_return_merge', '_return_ui', '_merge_watch_lines', '_lost_line', '_return_traffic',
        '_merge_port', '_merged_clear',
    ),
    statics=(
        '_copy_db', '_merge_watch_snapshot', '_pubkeys_removed', '_merge_refusal',
    ),
)
sys.modules[__name__] = _m

"""c9deliver.py — часть пакета journal (см. __init__): сторона резерва — журнал
данных гостя основе, которая ждёт его по отметке С9.

Тело — в модуле агента `awgbot.agent.reserve.journal.c9deliver`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import c9deliver as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'event': ('awgbot.util.rsvjrn', 'event'),
})
_m.ReserveC9DeliverMixin = _wire.mixin('ReserveC9DeliverMixin', _m, '',
    methods=(
        '_c9_deliver_want', '_c9d', 'reserve_c9_deliver_tick', 'reserve_c9_deliver_acked',
        'reserve_c9_deliver_need', '_c9d_records', 'reserve_gj_disk_done', '_c9d_jev', '_c9d_acts',
    ),
    statics=(
        '_c9d_pause',
    ),
)
sys.modules[__name__] = _m

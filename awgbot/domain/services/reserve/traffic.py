"""traffic.py — часть пакета reserve (см. __init__): итоги трафика через резерв.
`rsv_traffic` — {"out": накопитель (мои у резерва), "in": накопитель (его у
меня)}; месячный накопитель — util/monthacc; закрытый месяц — в таблицу
`reserve_traffic_monthly`. «in» считает резерв по счётчикам клона в зоне
(раз в минуту, пока serving); «out» — основа по дельтам реплики против
снимка при возврате.

Тело — в модуле агента `awgbot.agent.reserve.move.traffic`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import traffic as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'monthacc': ('awgbot.util', 'monthacc'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'rsvzonenet': ('awgbot.infra', 'rsvzonenet'),
})
_m.ReserveTrafficMixin = _wire.mixin('ReserveTrafficMixin', _m, '',
    methods=(
        '_traffic', '_traffic_month', '_traffic_put', 'reserve_traffic_out_add', 'reserve_traffic_in_tick',
        'reserve_traffic_in_close', '_clone_counters',
    ),
)
sys.modules[__name__] = _m

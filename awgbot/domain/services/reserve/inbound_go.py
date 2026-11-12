"""inbound_go.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — переезд кнопкой со стороны резерва (вынесено из inbound): `go_req`
основы — предусловия (`reserve_open_block` без ящика кода), зона, процесс
открытия в режиме ожидания конверта; `go{sealed, oid}` — конверт с `K`
второй строкой процессу, который ждёт его под тем же `oid` (шаг `eph`),
повтор после передачи — молча; `go{k}` открытым — только от основы без
`seal1`. Отказ конверту, пока процесс его ждёт, — срыв приёма целиком
(`_take_fail`). Автомат приёма и такт — в inbound.

Тело — в модуле агента `awgbot.agent.reserve.move.inbound_go`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import inbound_go as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInboundGoMixin = _wire.mixin('ReserveInboundGoMixin', _m, '',
    methods=(
        'reserve_go_req_in', 'reserve_go_in', 'reserve_go_refused', 'reserve_refused_here',
        '_launch_leftovers_drop', '_go_sealed', '_go_launch',
    ),
)
sys.modules[__name__] = _m

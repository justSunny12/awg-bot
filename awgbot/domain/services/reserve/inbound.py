"""inbound.py — часть пакета reserve (см. __init__): «пользователи основы у меня» —
сторона резерва: автомат приёма, такт процесса открытия, зона, обслуживание;
`go_req`/`go` основы — в inbound_go, возврат (`back_req`, handback, `evict`) — в
inbound_back.

Тело — в модуле агента `awgbot.agent.reserve.move.inbound`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import inbound as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'tg_prepare': ('awgbot.runtime.tgexec', 'prepare'),
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveInboundMixin = _wire.mixin('ReserveInboundMixin', _m, '',
    methods=(
        '_inn', '_in_step', 'reserve_in_tick', '_tick_taking', '_tick_done_wait', '_webhook_port',
        '_take_fail', '_take_fail_do', 'reserve_released_store', '_word_oid',
        'reserve_guest_tg_taken', '_tg_taken_serve', '_tick_serving',
    ),
)
sys.modules[__name__] = _m

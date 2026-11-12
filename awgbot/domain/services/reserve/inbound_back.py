"""inbound_back.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — их возврат основе и пересылка хвоста (вынесено из inbound).

Тело — в модуле агента `awgbot.agent.reserve.move.inbound_back`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import inbound_back as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'nets': ('awgbot.util', 'nets'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'nftguard': ('awgbot.infra', 'nftguard'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInboundBackMixin = _wire.mixin('ReserveInboundBackMixin', _m, '',
    methods=(
        '_relay_yield', '_relay_restore', '_tick_releasing', '_back_after_released',
        '_tick_released_wait', 'reserve_resume_in', 'reserve_resume', 'reserve_back_in', '_back_before_clone',
        '_tick_relay', '_relay_last_traffic', 'reserve_back_req_in', 'reserve_guest_replica_in',
        'reserve_evict_check', 'reserve_guest_back_req',
    ),
    statics=(
        '_relay_host_ip',
    ),
)
sys.modules[__name__] = _m

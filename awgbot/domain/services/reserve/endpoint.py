"""endpoint.py — часть пакета reserve (см. __init__): адреса сторон линка пары —
адрес второй стороны в конфиг линка, «где я тебя вижу» в `st` и сверка своего адреса.

Тело — в модуле агента `awgbot.agent.reserve.session.endpoint`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.session import endpoint as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'coreclient': ('awgbot.infra', 'coreclient'),
})
_m.ReserveEndpointMixin = _wire.mixin('ReserveEndpointMixin', _m, '',
    methods=(
        '_pair_peer_now', 'reserve_endpoint_tick', 'reserve_you_st', '_own_ip_recorded', 'reserve_self_seen_in',
    ),
)
sys.modules[__name__] = _m

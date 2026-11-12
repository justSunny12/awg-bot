"""state.py — часть пакета reserve (см. __init__): пара в БД и ключи `rsv_*`
состояния, состояния направлений.

Тело — в модуле агента `awgbot.agent.reserve.pair.state`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import state as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'compat_after': ('awgbot.domain.services.reserve', 'compat_after'),
})
_m.ReserveStateMixin = _wire.mixin('ReserveStateMixin', _m, '',
    methods=(
        'rsv_get', 'rsv_put', 'rsv_update', 'rsv_clear_all', 'reserve_peer', 'reserve_paired',
        'reserve_peer_name', 'reserve_peer_state', 'reserve_after_version', 'reserve_out',
        'reserve_in', 'reserve_poll', 'reserve_set_out', '_out_is', '_out_cas', 'reserve_set_in',
        'reserve_set_poll', 'reserve_busy', 'reserve_hosting', 'reserve_zone_free', 'reserve_away',
    ),
)
sys.modules[__name__] = _m

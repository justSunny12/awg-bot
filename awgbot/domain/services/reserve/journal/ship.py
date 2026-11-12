"""ship.py — часть пакета journal (см. __init__): своя линия данных к резерву —
события держателя и пачки счётчиков основы.

Тело — в модуле агента `awgbot.agent.reserve.journal.ship`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import ship as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'pairproto': ('awgbot.util', 'pairproto'),
    'schema_too_old': ('awgbot.util.rsvjrn', 'schema_too_old'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'event': ('awgbot.util.rsvjrn', 'event'),
})
_m.ReserveShipMixin = _wire.mixin('ReserveShipMixin', _m, '',
    methods=(
        '_jrn_caps', 'reserve_jrn_on', 'reserve_jrn_moved', 'reserve_jrn_sync', '_jrn_sess',
        '_jrn_sess_reset', '_jrn_out', '_jrn_snap_need', 'reserve_jrn_new_k', 'reserve_jrn_keep_in',
        'reserve_jrn_snap_ok', '_jrn_snap_begin', 'reserve_jrn_snap_dropped',
        'reserve_jrn_snap_due', '_jrn_quiet', '_jrn_peer_serving', 'reserve_jrn_tick',
        '_jrn_tick_line', '_jrn_events_out', '_jrn_cnt_timer_due', '_jrn_counts_rec',
        '_jrn_counts_out', 'reserve_jrn_flush', 'reserve_jrn_synced_at', 'reserve_jrn_all_acked',
        '_jrn_ack_in', '_jrn_need_in', '_jrn_has', '_jrn_cack_in',
    ),
    statics=(
        '_jrn_snap_next', '_jrn_cnt_delay',
    ),
)
sys.modules[__name__] = _m

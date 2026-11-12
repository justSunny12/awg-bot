"""tail.py — часть пакета journal (см. __init__): хвост старой эпохи.

Тело — в модуле агента `awgbot.agent.reserve.journal.tail`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import tail as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    'pairproto': ('awgbot.util', 'pairproto'),
    'schema_too_old': ('awgbot.util.rsvjrn', 'schema_too_old'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'ClientBlock': ('awgbot.agent.blocks', 'ClientBlock'),
    'DeviceBlock': ('awgbot.agent.blocks', 'DeviceBlock'),
    'awg': ('awgbot.infra', 'awg'),
    'event': ('awgbot.util.rsvjrn', 'event'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveTailMixin = _wire.mixin('ReserveTailMixin', _m, '',
    methods=(
        'reserve_tail_pending', 'reserve_tail_finalize', 'reserve_tail_undo_peers', '_tail_parts',
        'reserve_tail_out', 'reserve_tail_blocks', 'reserve_tail_settle', 'reserve_tail_self', '_tail_self_done',
        '_tail_expected', '_tail_assemble', 'reserve_tail_in', '_tail_done_write', '_tail_reply',
        '_tail_side_effects', '_tail_recheck', 'reserve_tail_ok_in', 'reserve_tail_keys_clear',
        'reserve_refuse_update_if_waiting', 'reserve_tail_return_why',
    ),
)
sys.modules[__name__] = _m

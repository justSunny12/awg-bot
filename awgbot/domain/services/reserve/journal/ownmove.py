"""ownmove.py — часть пакета journal (см. __init__): свой перенос хвоста — один раз.

Тело — в модуле агента `awgbot.agent.reserve.journal.ownmove`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import ownmove as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveOwnMoveMixin = _wire.mixin('ReserveOwnMoveMixin', _m, '',
    methods=(
        '_own_moves', '_own_moved_put', '_own_moved_write', '_own_move', '_own_moved_finish', '_own_moved_done',
        '_own_moved_note', '_own_moved_notes', 'guest_jrn_notes', '_own_moved_out', 'reserve_tail_self',
        '_own_moved_waiting', '_tail_answered',
        'reserve_own_moved_pending',
    ),
)
sys.modules[__name__] = _m

"""tail_notes.py — часть пакета journal (см. __init__): уведомление по переносу
хвоста старой эпохи — одно на перенос (tail, c9, guestj).

Тело — в модуле агента `awgbot.agent.reserve.journal.tail_notes`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import tail_notes as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'more_line': ('awgbot.util.textfmt.tail', 'more_line'),
    'profile_link': ('awgbot.util.textfmt.base', 'profile_link'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
    'snap_param_sync': ('awgbot.infra.db.listsnap', 'snap_param'),
})
_m.ReserveTailNotesMixin = _wire.mixin('ReserveTailNotesMixin', _m, '',
    methods=(
        '_tail_names', '_tail_notes', '_c9_unmoved_notes', '_tail_line', 'reserve_tail_notes',
    ),
)
sys.modules[__name__] = _m

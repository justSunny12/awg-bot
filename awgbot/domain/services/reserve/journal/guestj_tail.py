"""guestj_tail.py — часть пакета journal (см. __init__): свой хвост гостя —
перенос поверх его базы (возврат права записи и хвост после открытия).

Тело — в модуле агента `awgbot.agent.reserve.journal.guestj_tail`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import guestj_tail as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveGuestTailMixin = _wire.mixin('ReserveGuestTailMixin', _m, '',
    methods=(
        '_gj_tail_move', '_gj_open_tail', '_gj_open_tail_try', '_gj_open_tail_do', '_gj_own_tail_unmoved',
        '_gj_own_fence', '_gj_own_refence', '_gj_own_fenced_by_me', '_tail_mark_get', '_tail_mark_put',
    ),
)
sys.modules[__name__] = _m

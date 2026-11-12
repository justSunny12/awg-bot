"""guestj_yield.py — часть пакета journal (см. __init__): уступка эпохи гостем, у
которого хвост из открытия ещё не перенесён.

Тело — в модуле агента `awgbot.agent.reserve.journal.guestj_yield`: функции модуля. Здесь из них собирается
прежний класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import guestj_yield as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveGuestYieldMixin = _wire.mixin('ReserveGuestYieldMixin', _m, '',
    methods=(
        '_gj_open_tail_clash', '_gj_yield_fenced_by_me', '_gj_yield_foreign_fence', '_gj_would_yield',
        '_gj_yield_ready', '_gj_yield_release', '_gj_yield_resume',
    ),
)
sys.modules[__name__] = _m

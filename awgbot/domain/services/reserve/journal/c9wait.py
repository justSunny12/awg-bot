"""c9wait.py — часть пакета journal (см. __init__): ожидание правок бота на
резерве по отметке С9 (`rsv_c9`, journal/c9) без рычага — плашка карточки и
«🗑 Не ждать».

Тело — в модуле агента `awgbot.agent.reserve.journal.c9wait`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import c9wait as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveC9WaitMixin = _wire.mixin('ReserveC9WaitMixin', _m, '',
    methods=(
        '_c9_since_ts', 'reserve_c9_stamp', '_c9_wait_mark', '_c9_got_ts', '_c9_progressing',
        'reserve_c9_drop_why', 'reserve_c9_wait_view', 'reserve_c9_drop',
    ),
)
sys.modules[__name__] = _m

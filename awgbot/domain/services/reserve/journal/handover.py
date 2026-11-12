"""handover.py — часть пакета journal (см. __init__): передача права записи при
переезде кнопкой и возврате, когда направление идёт журналом.

Тело — в модуле агента `awgbot.agent.reserve.journal.handover`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import handover as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'RELEASED_WAIT_S': ('awgbot.domain.services.reserve.outbound', 'RELEASED_WAIT_S'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'event': ('awgbot.util.rsvjrn', 'event'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveHandoverMixin = _wire.mixin('ReserveHandoverMixin', _m, '',
    methods=(
        '_release_jrn', 'reserve_released_jrn_store', 'reserve_guest_hello_jrn',
        'reserve_guest_journal_release', 'reserve_guest_released_jrn', 'reserve_released_jrn_in', '_released_unmoved_home',
        '_jrn_back_caught_up', 'reserve_jrn_back_tick', '_jrn_back_take', 'reserve_guest_ro_in',
        'reserve_guest_ro_view', 'reserve_guest_rearm_check', 'reserve_guest_rearm_take',
        'reserve_guest_rearm_undo', '_rearm_tg_taken', 'reserve_guest_rearm_tg_view', 'reserve_guest_rearm_done',
        'reserve_guest_rearm_tg_pending',
    ),
)
sys.modules[__name__] = _m

"""guestj.py — часть пакета journal (см. __init__): гость
(гость) с журналом.

Тело — в модуле агента `awgbot.agent.reserve.journal.guestj`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import guestj as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'schema_too_old': ('awgbot.util.rsvjrn', 'schema_too_old'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'Store': ('awgbot.util.rsvjrn.segments', 'Store'),
    'event': ('awgbot.util.rsvjrn', 'event'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'supersede': ('awgbot.util.rsvjrn', 'supersede'),
})
_m.ReserveGuestJournalMixin = _wire.mixin('ReserveGuestJournalMixin', _m, '',
    methods=(
        'guest_jrn_store', 'guest_jrn_on', 'guest_jrn_status', 'guest_can_take_tg', '_gj',
        'guest_jrn_tick', '_gj_events', '_gj_counts', '_gj_catch_up', 'guest_jrn_take_tg',
        'guest_jrn_in', '_gj_takeover', '_gj_rearm', '_gj_rearm_finish', '_gj_rearm_disk', '_gj_rearm_tail', '_gj_rearm_resume',
        'guest_jrn_ro', '_gj_yield_mark', '_gj_yielded',
        '_gj_yielded_put', 'guest_jrn_drained',
        'guest_jrn_release',
    ),
)
sys.modules[__name__] = _m

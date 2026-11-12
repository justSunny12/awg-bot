"""route.py — часть пакета journal (см. __init__): разбор сообщений журнала по
линии данных.

Тело — в модуле агента `awgbot.agent.reserve.journal.route`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import route as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'event': ('awgbot.util.rsvjrn', 'event'),
})
_m.ReserveJournalRouteMixin = _wire.mixin('ReserveJournalRouteMixin', _m, '',
    methods=(
        'reserve_jrn_in', '_keep_serve_base', '_keep_need_epoch', '_jrn_mine_in', '_jrn_stale_in',
        'reserve_guest_jrn_word', '_keep_serve_guest',
    ),
    statics=(
        '_store_run',
    ),
)
sys.modules[__name__] = _m

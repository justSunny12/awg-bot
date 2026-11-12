"""keep.py — часть пакета journal (см. __init__): сторона резерва — хранение
журнала второй стороны (её линии данных).

Тело — в модуле агента `awgbot.agent.reserve.journal.keep`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import keep as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'reserve_dir': ('awgbot.domain.services.reserve.package', 'reserve_dir'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'Store': ('awgbot.util.rsvjrn.segments', 'Store'),
    'event': ('awgbot.util.rsvjrn', 'event'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveKeepMixin = _wire.mixin('ReserveKeepMixin', _m, '',
    methods=(
        'reserve_keep_store', '_keep', 'reserve_keep_line', 'reserve_keep_snapshot_in',
        '_keep_meta_write', 'reserve_keep_mine_in', 'reserve_keep_drop', 'reserve_keep_view',
        '_keep_disk_view', '_keep_guest_disk', 'reserve_guest_jrn_seen', '_keep_guest_int',
        '_keep_jev_in', '_keep_store_failed', '_keep_jcnt_in',
    ),
)
sys.modules[__name__] = _m

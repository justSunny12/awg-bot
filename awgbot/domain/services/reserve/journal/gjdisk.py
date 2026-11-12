"""gjdisk.py — часть пакета journal (см. __init__): журнал гостя на диске резерва —
со стороны основы (метка перенесённого, эпоха выше журнала гостя дома).

Тело — в модуле агента `awgbot.agent.reserve.journal.gjdisk`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import gjdisk as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
})
_m.ReserveGuestDiskMixin = _wire.mixin('ReserveGuestDiskMixin', _m, '',
    methods=(
        'reserve_gj_moved_sweep', 'reserve_gj_moved_st_part', 'reserve_jrn_stale_disk',
    ),
)
sys.modules[__name__] = _m

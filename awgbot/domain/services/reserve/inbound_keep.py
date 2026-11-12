"""inbound_keep.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — запись DNS уже сменил процесс открытия, а приём сорвался.

Тело — в модуле агента `awgbot.agent.reserve.move.inbound_keep`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import inbound_keep as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'tg_prepare': ('awgbot.runtime.tgexec', 'prepare'),
    'dnsapi': ('awgbot.util', 'dnsapi'),
    'rk': ('awgbot.domain.notices', 'reserve_keep'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInboundKeepMixin = _wire.mixin('ReserveInboundKeepMixin', _m, '',
    methods=(
        '_rec_observe', '_rec_moved', '_open_secret_drop', '_take_keep', '_keep_told',
        '_tick_relaunch', '_primary_back_ok', '_tick_keep', '_keep_due', '_tick_rec_wait',
        '_tick_serve_retry', 'reserve_in_keep',
    ),
    statics=(
        '_in_by_k', '_clones_up',
    ),
)
sys.modules[__name__] = _m

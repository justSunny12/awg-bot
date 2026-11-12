"""inbound_recwait.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — исход смены записи DNS процессом открытия неизвестен.

Тело — в модуле агента `awgbot.agent.reserve.move.inbound_recwait`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import inbound_recwait as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'tg_prepare': ('awgbot.runtime.tgexec', 'prepare'),
    'dnsapi': ('awgbot.util', 'dnsapi'),
    'rk': ('awgbot.domain.notices', 'reserve_keep'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInboundRecWaitMixin = _wire.mixin('ReserveInboundRecWaitMixin', _m, '',
    methods=(
        '_rec_try_observe', '_rec_unknown', '_rec_wait_notes', '_take_rec_wait',
        '_tick_rec_unknown', '_rec_confirm', '_rec_rebooted', '_rec_reboot_fail',
    ),
    statics=(
        '_rec_auth',
    ),
)
sys.modules[__name__] = _m

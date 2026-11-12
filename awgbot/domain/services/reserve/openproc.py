"""openproc.py — часть пакета reserve (см. __init__): запуск процесса открытия
пакета (tools/rsvopen) на резерве — выделено из inbound (там автомат приёма).

Тело — в модуле агента `awgbot.agent.reserve.move.openproc`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import openproc as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'bootid': ('awgbot.infra', 'bootid'),
    'nftguard': ('awgbot.infra', 'nftguard'),
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'quoprobe': ('awgbot.infra', 'quoprobe'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'rsvopenctl': ('awgbot.infra', 'rsvopenctl'),
})
_m.ReserveOpenProcMixin = _wire.mixin('ReserveOpenProcMixin', _m, '',
    methods=(
        '_open_payload', '_rsvopen_launch', '_rsvopen_forget', '_rsvopen_send', '_rsvopen_exit',
        '_rsvopen_gone',
    ),
    statics=(
        '_rsvopen_stop', '_host_boot',
    ),
)
sys.modules[__name__] = _m

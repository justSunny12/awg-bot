"""pairing.py — часть пакета reserve (см. __init__): сопряжение серверов кодом.

Тело — в модуле агента `awgbot.agent.reserve.pair.pairing`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import pairing as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
})
_m.ReservePairingMixin = _wire.mixin('ReservePairingMixin', _m, '',
    methods=(
        '_my_hello_fields', '_client_ports', 'reserve_accept_parse', 'reserve_accept_go',
        'reserve_accept_hello_body', 'reserve_accept_eph_in', 'reserve_accept_ok_in',
        'reserve_pair_live_code', 'reserve_accept_commit', 'reserve_accept_abort',
        'reserve_pair_hello', 'reserve_pair_session_closed', 'reserve_pair_wait',
        'reserve_pair_code', 'reserve_pair_ok_body', 'reserve_pair_admin_in', '_own_host_or_empty',
        '_pair_linked',
    ),
    statics=(
        '_free_pair_port',
    ),
)
sys.modules[__name__] = _m

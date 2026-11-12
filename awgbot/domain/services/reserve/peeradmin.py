"""peeradmin.py — часть пакета reserve (см. __init__): роль админа второго
сервера в этом боте.

Тело — в модуле агента `awgbot.agent.reserve.pair.peeradmin`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import peeradmin as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReservePeerAdminMixin = _wire.mixin('ReservePeerAdminMixin', _m, '',
    methods=(
        'reserve_peer_admin_id', 'reserve_is_peer_admin', 'reserve_self_peer_admin',
        'reserve_code_sender_ok', 'reserve_peer_admin_client', 'reserve_peer_admin_is_client',
        'reserve_peer_admin_opened', 'reserve_peer_admin_summary', '_peer_admin_quorum', '_code_by',
        'reserve_code_prompt_data',
    ),
)
sys.modules[__name__] = _m

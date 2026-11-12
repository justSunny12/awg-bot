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
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'access_cache': ('awgbot.agent', 'access_cache'),
})
_m.ReservePeerAdminMixin = _wire.mixin('ReservePeerAdminMixin', _m, '',
    methods=(
        'reserve_peer_admin_id', 'reserve_peer_admin_ids', 'reserve_is_peer_admin', 'reserve_self_peer_admin',
        'reserve_code_sender_ok', 'reserve_peer_admin_client', 'reserve_peer_admin_is_client',
        '_peer_admin_bot_settle', 'reserve_peer_admin_opened_any',
        'reserve_peer_admin_opened', 'reserve_peer_admin_targets', 'reserve_peer_admin_summary', '_peer_admin_quorum', '_code_by',
        'reserve_code_prompt_data', 'reserve_own_admin_descriptor', 'reserve_admin_st_part', '_peer_admin_said',
        'reserve_peer_admin_refs', '_peer_admin_apply', '_peer_admin_take', '_peer_admin_link',
    ),
)
sys.modules[__name__] = _m

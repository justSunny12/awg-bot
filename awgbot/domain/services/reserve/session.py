"""session.py — часть пакета reserve (см. __init__): что сервисы отдают каналу
пары и что принимают из него.

Тело — в модуле агента `awgbot.agent.reserve.session.session`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.session import session as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvjrn': ('awgbot.util', 'rsvjrn'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'access_cache': ('awgbot.agent', 'access_cache'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'hostfiles': ('awgbot.infra', 'hostfiles'),
    'wgconf': ('awgbot.util', 'wgconf'),
})
_m.ReserveSessionMixin = _wire.mixin('ReserveSessionMixin', _m, '',
    methods=(
        'reserve_link_role', '_pair_cidr', 'reserve_listen_address', 'reserve_acceptor_address',
        'reserve_connect_address', 'reserve_channel_secret', '_pair_conf_text',
        'reserve_hello_body', 'reserve_st_body', '_rfp_st_part', '_quo_st_part', '_jrn_st_part',
        'reserve_guest_online_set', 'reserve_st_if_changed', 'reserve_st_sent_reset',
        'reserve_st_body_sent', '_healthy_safe', '_can_return_safe', 'reserve_st_in',
        '_reserve_compat_notes', '_my_side', 'reserve_directions', 'reserve_session_opened',
        'reserve_pair_confirm_tick', 'reserve_pair_sent_reset', 'reserve_pair_unsent',
        'reserve_session_closed', 'reserve_session_reset', 'reserve_last_word',
        'reserve_linked_msg', 'reserve_online', 'reserve_peer_gone',
    ),
    statics=(
        'reserve_channel_port', 'reserve_mem_free_mb', '_st_packed',
    ),
)
sys.modules[__name__] = _m

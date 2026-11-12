"""inbound.py — часть пакета quorum (см. __init__): слова каналов о кворуме.

Тело — в модуле агента `awgbot.agent.reserve.quorum.inbound`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import inbound as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveQuorumInboundMixin = _wire.mixin('ReserveQuorumInboundMixin', _m, '',
    methods=(
        'reserve_quorum_pair_in', '_quorum_peer_node', 'reserve_quorum_guest_in_kind',
        'reserve_quorum_link_in', 'reserve_quorum_guest_view_in', 'reserve_quorum_gw_view_in',
        'reserve_quorum_snapshot_in', '_quorum_point_given_in', 'reserve_ask_in',
        'reserve_ask_no_in', 'reserve_quorum_gw_views',
    ),
    props=(
        '_qgwviews',
    ),
)
sys.modules[__name__] = _m

"""tie.py — часть пакета quorum (см. __init__): ничья — громкая тревога обоим
админам и громкий отбой.

Тело — в модуле агента `awgbot.agent.reserve.quorum.tie`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import tie as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveQuorumTieMixin = _wire.mixin('ReserveQuorumTieMixin', _m, '',
    methods=(
        'reserve_quorum_tie', 'reserve_quorum_tie_over', '_quorum_tie_close', 'reserve_quorum_tie_moved',
        '_quorum_peer_admin_to', '_quorum_tie_info', 'reserve_quorum_leader_tie_tick', '_quorum_ltie_close',
        'reserve_quorum_leader_tie_moved', 'reserve_quorum_tie_view',
    ),
)
sys.modules[__name__] = _m

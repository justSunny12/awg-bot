"""members.py — часть пакета quorum (см. __init__): состав своей линии и
поколение, подтверждение второго сервера (`qmem`/`qmem_ok`), сторона линии,
цифры времени, причины «кворум не включён», поле `quo` в `st`.

Тело — в модуле агента `awgbot.agent.reserve.quorum.members`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import members as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Timing': ('awgbot.util.quorum.timing', 'Timing'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'lanspace': ('awgbot.util', 'lanspace'),
    'quoprobe': ('awgbot.infra', 'quoprobe'),
})
_m.ReserveQuorumMembersMixin = _wire.mixin('ReserveQuorumMembersMixin', _m, '',
    methods=(
        'reserve_quorum_side', 'reserve_quorum_timing', '_quorum_gw_nodes',
        'reserve_quorum_proposed', 'reserve_quorum_mine', 'reserve_quorum_pending',
        'reserve_quorum_refresh', 'reserve_qmem_body', 'reserve_qmem_in', 'reserve_qmem_ok_in',
        'reserve_quorum_peer_line', '_quorum_overlaps', 'reserve_quorum_off_reasons',
        'reserve_quorum_active', 'reserve_quorum_active_cached', 'reserve_quorum_active_reset',
        'reserve_quorum_act_leftover', 'reserve_quorum_decisions', 'reserve_quorum_wanted',
        'reserve_quorum_leader_host', 'reserve_quorum_st_part', 'reserve_quorum_timing_digits',
        'reserve_quorum_epoch',
    ),
    statics=(
        'reserve_quorum_settings', '_members_of',
    ),
)
sys.modules[__name__] = _m

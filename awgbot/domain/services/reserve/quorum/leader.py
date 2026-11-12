"""leader.py — часть пакета quorum (см. __init__): ответчик и счёт «да» у лидера
своей линии — правило `util/quorum/leader`.

Тело — в модуле агента `awgbot.agent.reserve.quorum.leader`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import leader as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Info': ('awgbot.util.quorum.probe', 'Info'),
    'Leader': ('awgbot.util.quorum.leader', 'Leader'),
    'Probe': ('awgbot.util.quorum.probe', 'Probe'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'quoprobe': ('awgbot.infra', 'quoprobe'),
})
_m.ReserveQuorumLeaderMixin = _wire.mixin('ReserveQuorumLeaderMixin', _m, '',
    methods=(
        '_quorum_leader_setup', 'reserve_quorum_leader_start', '_quorum_away_for_q2',
        'reserve_quorum_responder_addr', 'reserve_quorum_probe_in', '_quorum_info',
        'reserve_quorum_leader_tick', '_quorum_leader_tick', '_quorum_jrn_wants_fence', '_quorum_machine_sync',
        '_quorum_my_name', 'reserve_quorum_count', '_quorum_fenced_since_rec', 'reserve_quorum_guest_phase',
        '_quorum_guest_unarmed', '_quorum_guest_armed', 'reserve_quorum_guest_start',
        'reserve_quorum_guest_in', 'reserve_quorum_qcount_body', 'reserve_quorum_for_guest',
        'reserve_quorum_qcount_in',
    ),
    statics=(
        '_quorum_views_brief',
    ),
    props=(
        '_qleader',
    ),
)
sys.modules[__name__] = _m

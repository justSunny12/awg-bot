"""candidate.py — часть пакета quorum (см. __init__): правило кандидата о
линии второй стороны — правило `util/quorum/candidate` и исполнение решения.

Тело — в модуле агента `awgbot.agent.reserve.quorum.candidate`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import candidate as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Candidate': ('awgbot.util.quorum.candidate', 'Candidate'),
    'Info': ('awgbot.util.quorum.probe', 'Info'),
    'Timing': ('awgbot.util.quorum.timing', 'Timing'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
# Сроки переезда кнопкой прежде брались импортом внутри функции. Посредник «в момент обращения» годится
# только модулю и функции, а здесь числа в арифметике: значение ставится при импорте — срок постоянный,
# его не подменяют ни тесты, ни стенд.
_wire.inject(_m, {
    'EPH_WAIT_S': ('awgbot.domain.services.reserve.outbound', 'EPH_WAIT_S'),
    'PKG_WAIT_S': ('awgbot.domain.services.reserve.outbound', 'PKG_WAIT_S'),
})
_m.ReserveQuorumCandidateMixin = _wire.mixin('ReserveQuorumCandidateMixin', _m, '',
    methods=(
        '_quorum_candidate_setup', '_quorum_after_return', 'reserve_quorum_peer_timing_off',
        'reserve_quorum_own_blind', 'reserve_quorum_own_blind_since', '_quorum_candidate_feed',
        '_quorum_gw_channel_alive', 'reserve_quorum_candidate_tick', '_quorum_code_settle',
        '_quorum_took_tick', '_quorum_took_release', '_quorum_code_watch', '_quorum_known_e',
        '_quorum_to_gw', '_quorum_rel', '_quorum_take', '_quorum_peer_reachable',
        '_quorum_no_since', '_quorum_need', 'reserve_quorum_qshare_in', '_quorum_try_open',
        '_quorum_exec_tick', 'reserve_quorum_candidate_view',
    ),
    statics=(
        '_quorum_kind',
    ),
    props=(
        '_qcand',
    ),
)
sys.modules[__name__] = _m

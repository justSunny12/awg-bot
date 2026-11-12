"""voter.py — часть пакета quorum (см. __init__): свои пробы как голосующего —
о второй линии (её интерфейс AWG, зонд `awgq<l>h`) и о своём клоне в зоне
второго сервера (`awgq<l>r`, пока мои пользователи там) — правило
`util/quorum/voter`.

Тело — в модуле агента `awgbot.agent.reserve.quorum.voter`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import voter as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Probe': ('awgbot.util.quorum.probe', 'Probe'),
    'Reply': ('awgbot.util.quorum.probe', 'Reply'),
    'Voter': ('awgbot.util.quorum.voter', 'Voter'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveQuorumVoterMixin = _wire.mixin('ReserveQuorumVoterMixin', _m, '',
    methods=(
        '_quorum_my_node', 'reserve_quorum_voter_tick', 'reserve_quorum_reply_in',
        'reserve_quorum_probe_unsent', '_quorum_view_changed', '_quorum_line_gen',
        '_quorum_known_epoch', 'reserve_quorum_my_views', 'reserve_quorum_other_view',
    ),
    props=(
        '_qvoters',
    ),
)
sys.modules[__name__] = _m

"""keys.py — часть пакета quorum (см. __init__): ключи вокруг `M` (`rsv_qkeys`) —
прямая аварийного ключа `Mc` и ящик кода (с сопряжения, всегда), многочлен
большинства `Mq` и ящик кворума (пока кворум линии решает: v ≥ 2), обмен
`qkeys`/`qkeys_ok` со вторым сервером, точки шлюзам разделом `quorum`
документа (util/rsvkeys).

Тело — в модуле агента `awgbot.agent.reserve.quorum.keys`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import keys as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveQuorumKeysMixin = _wire.mixin('ReserveQuorumKeysMixin', _m, '',
    methods=(
        'reserve_qkeys', 'reserve_quorum_keys_on', 'reserve_quorum_poly_on',
        'reserve_quorum_keys_init', '_quorum_poly', '_quorum_qf', '_quorum_code_line',
        '_quorum_new_poly', '_quorum_new_code', 'reserve_quorum_after_m', 'reserve_quorum_code',
        'reserve_quorum_keys_sync', '_quorum_holders_gone', '_quorum_holders_note',
        '_quorum_keys_sync_on', '_quorum_enabled_notes', 'reserve_quorum_gw_point',
        'reserve_qkeys_body', 'reserve_qkeys_in', 'reserve_qkeys_ok_in', 'reserve_qkeys_reset',
        'reserve_quorum_peer_keys', 'reserve_quorum_keys_confirmed', 'reserve_quorum_keys_ok',
        'reserve_quorum_code_secret',
    ),
)
sys.modules[__name__] = _m

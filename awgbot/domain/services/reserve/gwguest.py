"""gwguest.py — часть пакета reserve (см. __init__): гостевой канал шлюзов основы
со стороны резерва — сессии, живость (счётчики сторон зоны, `ping`/`pong`),
слово `state{serving|idle, move, e}` шлюзам и первые слова новой сессии
(`state`, `qstate` с эпохой линии). Взгляды и решения о переезде — только у
кворума (quorum/*): `qview` и `qshare` шлюза уходят туда.

Тело — в модуле агента `awgbot.agent.reserve.session.gwguest`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.session import gwguest as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveGwGuestMixin = _wire.mixin('ReserveGwGuestMixin', _m, '',
    methods=(
        '_gw_thresholds', 'reserve_guest_opened', '_quorum_retake_on_hello',
        '_quorum_gw_view_forget', '_quorum_line_epoch_for_gw', '_quorum_qstate_body',
        'reserve_guest_closed', 'reserve_guest_in', 'reserve_gwguest_tick', 'reserve_gw_links_view',
        '_state_body', 'reserve_gw_state_actions',
    ),
    statics=(
        'reserve_gw_name',
    ),
    props=(
        '_gwv',
    ),
)
sys.modules[__name__] = _m

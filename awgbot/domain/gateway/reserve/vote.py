"""vote.py — часть пакета reserve агента (см. __init__): гостевой канал со
стороны шлюза — словарь `pairproto.GUEST_KINDS`: `hello{slot, caps}` в начале
сессии, `pong` на `ping`; входящие `state`, `ping` и слова кворума (`q*` —
quorum.py). Взгляд шлюза на сервер AWG — только зонд кворума (`qview` первым
словом новой сессии, quorum.py); уведомление о переезде (Т-РА3) — по своему
взгляду зонда в момент открытия пересылки.

Тело — в модуле агента `awgbot.agent.gw.reserve.vote`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import vote as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'log': ('awgbot.domain.gateway.base', 'log'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveVoteMixin = _wire.mixin('ReserveVoteMixin', _m, '',
    methods=(
        'reserve_guest_hello_body', 'reserve_guest_channel_key', 'reserve_guest_target',
        'reserve_guest_in', '_moved_notice', '_moved_notice_locked',
    ),
)
sys.modules[__name__] = _m

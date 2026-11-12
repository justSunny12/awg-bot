"""inbound_tgwait.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — VPN у меня, а бот основы здесь Telegram не взял (вынесено из inbound).

Тело — в модуле агента `awgbot.agent.channels.telegram.tgwait.inbound_tgwait`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.tgwait import inbound_tgwait as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'tg_prepare': ('awgbot.runtime.tgexec', 'prepare'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInboundTgWaitMixin = _wire.mixin('ReserveInboundTgWaitMixin', _m, '',
    methods=(
        '_take_keep_vpn', '_tick_tg_wait', 'reserve_in_tg', 'reserve_guest_tg_view',
        'reserve_guest_webhook_hold_why', 'reserve_peer_tg_taken_in',
    ),
)
sys.modules[__name__] = _m

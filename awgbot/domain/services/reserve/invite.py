"""invite.py — часть пакета reserve (см. __init__): приглашение в пару
(пригласивший) и его отмена.

Тело — в модуле агента `awgbot.agent.reserve.pair.invite`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import invite as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awglock': ('awgbot.infra', 'awglock'),
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'dnsapi': ('awgbot.util', 'dnsapi'),
    'linkscripts': ('awgbot.infra', 'linkscripts'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveInviteMixin = _wire.mixin('ReserveInviteMixin', _m, '',
    methods=(
        '_run_pair_script', '_pair_env', 'reserve_invite', 'reserve_invite_live',
        'reserve_pin_self_host', 'reserve_tools_missing', 'reserve_tools_ensure',
        'reserve_tools_tick', 'reserve_require_zone_tools', 'reserve_invite_issue',
        'reserve_invite_set_message', 'reserve_invite_cancel', '_invite_rollback',
        'reserve_invite_tick', 'reserve_has_gateway',
    ),
    statics=(
        '_invite_expired', '_awg_generation',
    ),
    consts=(
        '_TOOLS_RETRY_S',
    ),
)
sys.modules[__name__] = _m

"""outbound_return.py — часть пакета reserve (см. __init__): возврат пользователей с
резерва на стороне основы (выделено из outbound: там переезд кнопкой и away).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_return`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_return as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    'ReplicaMerged': ('awgbot.domain.services.reserve.merge_ops', 'ReplicaMerged'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
    'right': ('awgbot.agent.channels.telegram', 'right'),
    'FORCE_HOOK_PENDING_MAX': ('awgbot.agent.channels.telegram.right', 'HOOK_PENDING_MAX'),
    'FORCE_HOOK_ERR_S': ('awgbot.agent.channels.telegram.right', 'HOOK_ERR_S'),
})
_wire.late(_m, {
    'compat': ('awgbot.domain.services.reserve', 'compat'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rt': ('awgbot.domain.notices', 'reserve_tail'),
})
_m.ReserveReturnMixin = _wire.mixin('ReserveReturnMixin', _m, '',
    methods=(
        'reserve_can_return', 'reserve_return_dialog_data', '_peer_reachable',
        'reserve_return_check', 'reserve_force_check', 'reserve_force_webhook_check',
        'reserve_force_dialog_data', 'reserve_force_home', '_tick_force_take', '_tick_await_merge',
        '_home_back_resend', '_forced_no_merge', 'reserve_return_start', 'reserve_evict_in',
        '_tick_returning', '_return_without_replica', 'reserve_released_in', '_merge_replica',
        'reserve_return_after_restart', 'reserve_tg_taken_mark', 'reserve_relay_in',
        'reserve_wiped_in', '_return_done',
    ),
    statics=(
        '_taking_is_my_failed_move',
    ),
)
sys.modules[__name__] = _m

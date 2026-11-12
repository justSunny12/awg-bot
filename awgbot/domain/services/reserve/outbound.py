"""outbound.py — часть пакета reserve (см. __init__): «мои пользователи» на стороне
основы — автомат, такт и шаги переезда кнопкой, передача бота; проверка, старт,
срыв и слова резерва на переезде — в outbound_move, away и здоровье — в
outbound_health, шаги возврата — в outbound_return, слияние — в merge_ops
(автомат и сроки шагов — общие, здесь).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'pkgbot': ('awgbot.util.rsvpkg', 'bot'),
    'seal': ('awgbot.util.rsvpkg', 'seal'),
    'timeutil': ('awgbot.util', 'timeutil'),
    'right': ('awgbot.agent.channels.telegram', 'right'),
})
_wire.late(_m, {
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveOutboundMixin = _wire.mixin('ReserveOutboundMixin', _m, '',
    methods=(
        '_out', '_out_step', '_out_step_cas', 'reserve_move_gen', '_tg_away', 'reserve_out_tick', '_tick_home',
        '_quorum_adopted_past_me', '_webhook_away_past_me', '_tick_leaving', '_tick_record',
        '_record_no_target', '_own_unknown_tell', '_moved_tell', 'reserve_up_in', 'reserve_release_build',
        '_tg_reachable',
    ),
    statics=(
        '_expired',
    ),
)
sys.modules[__name__] = _m

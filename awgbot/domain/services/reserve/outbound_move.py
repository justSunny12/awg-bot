"""outbound_move.py — часть пакета reserve (см. __init__): «мои пользователи» —
переезд кнопкой: проверка и данные диалога, старт (leaving/pkg), срыв
(`_move_fail`: домой, `back` резерву, запись — обратно на себя), слова резерва
на переезде (`open_eph` — `K` конвертом к разовому ключу, `down`, `taken`) и
данные живого сообщения хода (вынесено из outbound: там автомат, такт шагов,
сроки и передача бота).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_move`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_move as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'seal': ('awgbot.util.rsvpkg', 'seal'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveMoveMixin = _wire.mixin('ReserveMoveMixin', _m, '',
    methods=(
        'reserve_move_check', 'reserve_move_dialog_data', 'reserve_move_start', '_move_fail',
        '_pkg_back_sent', 'reserve_pkg_peer_view',
        'reserve_open_eph_in', 'reserve_down_in', 'reserve_taken_in', 'reserve_move_live',
        '_online_count',
    ),
    statics=(
        '_word_foreign',
    ),
)
sys.modules[__name__] = _m

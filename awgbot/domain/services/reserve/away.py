"""away.py — часть пакета reserve (см. __init__): «пользователи у резерва» глазами
основы — отказы действий над хостом, пока пользователи не здесь (набор
обновлений, переезд профилей, восстановление, обновление: они разошлись бы
с репликой) и пока здесь пользователи и бот второго сервера (taking, serving,
releasing: код и данные менялись бы под гостем; в терминале то же решает
tools/rsvbusy.py), строка главного экрана админа (Т-Р17) и данные гостю по
локальному каналу (на стороне резерва — reserve_guest_state_view в guest.py).

Тело — в модуле агента `awgbot.agent.reserve.move.away`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import away as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveAwayMixin = _wire.mixin('ReserveAwayMixin', _m, '',
    methods=(
        'reserve_refuse_if_away', 'reserve_main_status', 'reserve_main_line',
        'reserve_blocks_to_send', 'reserve_return_mode', 'reserve_return_lever_button',
    ),
    statics=(
        '_main_reason',
    ),
)
sys.modules[__name__] = _m

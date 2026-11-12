"""notify.py — часть пакета reserve (см. __init__): уведомления пользователям о
переезде (Т-РК1, шлёт гость) и о возврате (Т-РК2, шлёт бот
основы на основе). Только тем, кто на связи (Р21): последнее рукопожатие не
старше `notify_online_minutes` к моменту опроса; минус заблокированные и
админ; при переезде — минус уже переехавшие (рукопожатие на клоне после
подъёма); при возврате — только идущие через резерв (эндпоинт — адрес
резерва). Один раз на переезд и на возврат. Звук — как у остальных
уведомлений пользователям: со звуком вне тихих часов (Р34).

Тело — в модуле агента `awgbot.agent.reserve.move.notify`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import notify as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvjrn': ('awgbot.util', 'rsvjrn'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveNotifyMixin = _wire.mixin('ReserveNotifyMixin', _m, '',
    methods=(
        '_online_window', '_recipient_profiles', '_recipients', '_recipient_parts', 'reserve_move_notified_reset',
        'reserve_move_notified_settle', 'guest_move_notify', 'reserve_return_notify_tick',
    ),
)
sys.modules[__name__] = _m

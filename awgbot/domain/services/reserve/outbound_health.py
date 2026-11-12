"""outbound_health.py — часть пакета reserve (см. __init__): «мои пользователи» —
away: здоровье основы и возврат сам (вынесено из outbound). Здорова ≥ HEALTHY_S
(свой AWG, линк пары, шлюз, Telegram достижим с этого сервера; под кворумом —
счёт Q2) → по рычагу «сразу» возврат сам (не чаще min_interval_minutes — пока
интервал держит, кнопка возврата есть, как «по кнопке»; после повторной той же
ошибки слияния — `merge_blocked`), «по кнопке» — Т-РУ6 через гость. Сорванное «забираю» кворума (`_share_remainder`) и
остаток вебхука у живого резерва без моих — домой с прежними отметками home.

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_health`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_health as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveOutHealthMixin = _wire.mixin('ReserveOutHealthMixin', _m, '',
    methods=(
        'reserve_healthy', 'reserve_return_hold_until', '_quorum_adopted_hosting_seen',
        '_share_remainder', '_tick_away',
    ),
)
sys.modules[__name__] = _m

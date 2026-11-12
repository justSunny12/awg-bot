"""compat.py — часть пакета reserve (см. __init__): возможности пары и матрица
направлений.

Тело — в модуле агента `awgbot.agent.reserve.pair.compat`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import compat as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'awglock': ('awgbot.infra', 'awglock'),
    'hostmetrics': ('awgbot.infra', 'hostmetrics'),
    'rsvjrn': ('awgbot.util', 'rsvjrn'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'triggers': ('awgbot.util.rsvjrn', 'triggers'),
})
sys.modules[__name__] = _m

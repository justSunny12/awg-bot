"""Итог аварийного кода — прямо в ответе на сообщение (Т-РН3).

Тело — в модуле агента `awgbot.agent.reserve.opening.codewait`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.opening import codewait as _m
from awgbot.domain.services.reserve import _wire

_wire.late(_m, {
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
sys.modules[__name__] = _m

"""uplink.py — перерезолв аплинка шлюза: адрес для пользователей переехал — аплинк идёт
на новый адрес.

Тело — в модуле агента `awgbot.agent.gw.reserve.uplink`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import uplink as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'gwguard': ('awgbot.infra', 'gwguard'),
    'jsonfile': ('awgbot.util', 'jsonfile'),
    'nets': ('awgbot.util', 'nets'),
})
_wire.late(_m, {
    'dnsapi': ('awgbot.util', 'dnsapi'),
})
sys.modules[__name__] = _m

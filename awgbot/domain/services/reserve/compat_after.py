"""compat_after.py — часть пакета reserve (см. __init__): что перестанет работать
в паре, когда этот сервер сменит выпуск (обновление, откат).

Тело — в модуле агента `awgbot.agent.reserve.pair.compat_after`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import compat_after as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'compat': ('awgbot.domain.services.reserve', 'compat'),
})
sys.modules[__name__] = _m

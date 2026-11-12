"""screen.py — часть пакета rfpeer: данные строк карточки обеих сторон и экрана роли.

Тело — в модуле агента `awgbot.agent.reserve.rfpeer.screen`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.rfpeer import screen as _m
from awgbot.domain.services.reserve import _wire

_m.ReserveRfScreenMixin = _wire.mixin('ReserveRfScreenMixin', _m, '',
    methods=(
        'reserve_rfpeer_view',
    ),
)
sys.modules[__name__] = _m

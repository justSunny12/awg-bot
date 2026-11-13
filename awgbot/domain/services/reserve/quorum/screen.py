"""screen.py — часть пакета quorum (см. __init__): данные блока голосов карточки
«🛟 Резерв» (Т-К1…Т-К3, Т-К20) и экрана роли админа второго сервера (Т-К22)
— одним словарём, без расчётов в слое бота.

Тело — в модуле агента `awgbot.agent.reserve.quorum.screen`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import screen as _m
from awgbot.domain.services.reserve import _wire

_m.ReserveQuorumScreenMixin = _wire.mixin('ReserveQuorumScreenMixin', _m, '',
    methods=(
        '_quorum_node_name', 'reserve_quorum_card', '_quorum_card_build', '_quorum_gw_voice_current',
        '_quorum_correlation_cached',
    ),
)
sys.modules[__name__] = _m

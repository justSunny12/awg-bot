"""screen.py — часть пакета reserve (см. __init__): данные экранов раздела
«🛟 Резерв» — без пары и карточки — одним словарём, чтобы слой бота ничего
не считал сам.

Тело — в модуле агента `awgbot.agent.reserve.pair.screen`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.pair import screen as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HEALTHY_S': ('awgbot.domain.services.reserve.outbound', 'HEALTHY_S'),
    'return_mode': ('awgbot.domain.services.reserve.away', 'return_mode'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'month_name': ('awgbot.util.textfmt', 'month_name'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'volume': ('awgbot.util.textfmt', 'volume'),
})
_m.ReserveScreenMixin = _wire.mixin('ReserveScreenMixin', _m, '',
    methods=(
        '_reserve_gateways_view', 'reserve_section_data', 'reserve_card_data', 'reserve_card_view',
        '_reserve_ret_hold_view', '_reserve_pkg_mem_view', '_quorum_card_safe',
        '_reserve_traffic_view',
    ),
)
sys.modules[__name__] = _m

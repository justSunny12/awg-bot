"""tgpool.py — часть пакета reserve (см. __init__): пул адресов Telegram для
порта вебхука гостя.

Тело — в модуле агента `awgbot.agent.channels.telegram.pool.tgpool`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.pool import tgpool as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'jsonfile': ('awgbot.util', 'jsonfile'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'net4': ('awgbot.util', 'net4'),
    'nftguard': ('awgbot.infra', 'nftguard'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveTgPoolMixin = _wire.mixin('ReserveTgPoolMixin', _m, '',
    methods=(
        '_tg_pool_cfg', 'reserve_tg_pool_due', 'reserve_tg_pool_refresh_soon',
        'reserve_tg_pool_tick', 'reserve_tg_learn_tick', 'reserve_tg_pool_pair_gone', 'reserve_tg_pool_view', '_rn',
    ),
    statics=(
        '_core', '_tg_pool_to_guest',
    ),
)
sys.modules[__name__] = _m

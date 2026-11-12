"""opening.py — часть пакета reserve (см. __init__): предусловия и запуск процесса
открытия зоны на резерве без ключа основы — по точкам ящика кворума или по
аварийному коду (кнопкой — outbound/inbound, с `go` основы). Общие предусловия
любого открытия — `reserve_open_block`; автоматический переезд сверх них ждёт
`min_interval_minutes` после состоявшегося автоматического переезда и
FAIL_DAMPER_S после срыва открытия.

Тело — в модуле агента `awgbot.agent.reserve.opening.opening`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.opening import opening as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'EPISODE_RESET': ('awgbot.domain.services.reserve.inbound_keep', 'EPISODE_RESET'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
# Срок процесса открытия прежде брался импортом внутри функции. Посредник «в момент обращения» годится
# только модулю и функции, а здесь число: значение ставится при импорте — срок постоянный, его не
# подменяют ни тесты, ни стенд.
_wire.inject(_m, {
    'OPEN_WAIT_S': ('awgbot.domain.services.reserve.inbound', 'OPEN_WAIT_S'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
})
_m.ReserveOpeningMixin = _wire.mixin('ReserveOpeningMixin', _m, '',
    methods=(
        'reserve_open_block', 'reserve_dns_manual_why', 'reserve_auto_block',
        'reserve_open_by_points', '_gw_refusal_word', '_open_wait_s',
    ),
)
sys.modules[__name__] = _m

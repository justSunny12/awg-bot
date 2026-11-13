"""dns.py — часть пакета reserve (см. __init__): запись DNS адреса для пользователей —
арбитр VPN. Настройка провайдера (`rsv_dns`: provider, name, token, user,
server), чтение и смена записи через API, факт — у авторитетного сервера
зоны, надзор за записью (указывает не сюда, а переезда не было — Т-РУ16),
собственный адрес сервера.

Тело — в модуле агента `awgbot.agent.reserve.record.dns`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.record import dns as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'dnsapi': ('awgbot.util', 'dnsapi'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveDnsMixin = _wire.mixin('ReserveDnsMixin', _m, '',
    methods=(
        'reserve_dns', 'reserve_dns_name', 'reserve_dns_provider', 'reserve_dns_automatic',
        'reserve_dns_set_provider', 'reserve_dns_set_token', 'reserve_dns_forget_token',
        'reserve_dns_check', 'reserve_dns_switch', 'reserve_dns_points_to', 'reserve_own_ip',
        'reserve_peer_ip', 'reserve_dns_line_data', 'reserve_dns_screen_data',
        '_record_proven', 'reserve_record_watch_tick', 'reserve_record_return',
    ),
)
sys.modules[__name__] = _m

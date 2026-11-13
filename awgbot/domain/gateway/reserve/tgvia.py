"""tgvia.py — часть пакета reserve агента (см. __init__): выход агента в Telegram
через линк к резерву `awgrsv`, когда аплинк молчит,
и немедленный перерезолв аплинка по записи у авторитетного сервера.

Тело — в модуле агента `awgbot.agent.channels.telegram.gwvia.tgvia`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.gwvia import tgvia as _m
from awgbot.domain.services.reserve import _wire
from awgbot.util import jsonfile


def _write(data: dict, path) -> None:
    """Запись раздела reserve.json для тел обхода: они ещё исполняются на объекте сервисов, а
    запись стороны резерва — её метод над портом файлов. Файл, замок и способ записи — те же."""
    jsonfile.write(path, data)


_m._write = _write
_wire.inject(_m, {
    'STORE_LOCK': ('awgbot.domain.gateway.reserve.store', 'STORE_LOCK'),
    '_thread_of': ('awgbot.domain.gateway.reserve.store', '_thread_of'),
    'log': ('awgbot.domain.gateway.base', 'log'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'gwguard': ('awgbot.infra', 'gwguard'),
    'rsvlink': ('awgbot.infra.gwguard', 'rsv'),
    'uplink': ('awgbot.domain.gateway.reserve', 'uplink'),
    'uplinktxn': ('awgbot.infra.gwguard', 'uplinktxn'),
    'netsock': ('awgbot.infra', 'netsock'),
})
_m.ReserveTgViaMixin = _wire.mixin('ReserveTgViaMixin', _m, '',
    methods=(
        'reserve_tgvia_tick', '_tgvia_on', '_tgvia_off', '_reresolve_tick',
        'reserve_reresolve_done', 'reserve_tgvia_view',
    ),
    statics=(
        '_tgvia_uplink_if', '_tgvia_rsv_if', '_tgvia_link_present', '_tgvia_probe',
        '_tgvia_resolvers', '_tgvia_stale', '_tgvia_fresh',
    ),
)
sys.modules[__name__] = _m

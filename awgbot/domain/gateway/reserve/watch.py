"""watch.py — часть пакета reserve агента (см. __init__): наблюдатель резерва —
счётчик `rx` линка `awgrsv`, пропуски keepalive и проба `ping` по гостевому
каналу по подозрению (util/livestep). Взгляд на сервер AWG — зонд кворума
(quorum.py), наблюдателя основы здесь нет. Строка панели (Т-РА1), здоровье
(Т-РА2) и поле `rsv` снимка.

Тело — в модуле агента `awgbot.agent.gw.reserve.watch`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import watch as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'log': ('awgbot.domain.gateway.base', 'log'),
    'rsvlink': ('awgbot.infra.gwguard', 'rsv'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.ReserveWatchMixin = _wire.mixin('ReserveWatchMixin', _m, '',
    methods=(
        '_rsv_thresholds', 'reserve_watch_tick', '_reserve_rx', 'reserve_guest_pong_in',
        'reserve_guest_word', 'reserve_seen',
    ),
    props=(
        '_rsv_lv_reserve',
    ),
)
sys.modules[__name__] = _m

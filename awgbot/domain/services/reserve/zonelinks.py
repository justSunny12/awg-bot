"""zonelinks.py — часть пакета reserve (см. __init__): стороны постоянных
линков шлюзов основы в гостевой зоне — сторона резерва. По `slots` основы
(открытый ключ шлюзовой стороны и PSK на слот) резерв заводит сторону зоны:
свои ключи, порт, /30 из `reserve.rsv_cidrs` (зона — первый адрес, шлюз —
второй), обфускацию; пишет конфиг в `reserve/links/awglink<N>.conf` (его
поднимает скрипт зоны `--shell`), держит параметры в `rsv_guest_links` и
отвечает `slots_ok`. Порты сторон — в файервол хоста (UDP-сокет у хоста).

Тело — в модуле агента `awgbot.agent.reserve.zone.zonelinks`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.zone import zonelinks as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
    'wgkeys': ('awgbot.util', 'wgkeys'),
})
_wire.late(_m, {
    'netns': ('awgbot.util', 'netns'),
    'nftguard': ('awgbot.infra', 'nftguard'),
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'rsvzone': ('awgbot.infra', 'rsvzone'),
    'rsvzonenet': ('awgbot.infra', 'rsvzonenet'),
})
_m.ReserveZoneLinksMixin = _wire.mixin('ReserveZoneLinksMixin', _m, '',
    methods=(
        'reserve_guest_links', '_rsv_cidr_for', '_free_port', 'reserve_slots_in',
        'reserve_zone_shell_ensure', '_write_zone_link', '_remove_zone_link',
        'reserve_zone_links_drop', 'reserve_zone_link_rx',
    ),
    statics=(
        '_guest_channel_port',
    ),
)
sys.modules[__name__] = _m

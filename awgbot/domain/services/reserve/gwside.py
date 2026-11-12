"""gwside.py — часть пакета reserve (см. __init__): постоянные линки моих
шлюзов к резерву — сторона основы. Ключи шлюзовых сторон (`rsv_gw_links`:
по слоту — закрытый ключ шлюза, PSK, параметры стороны зоны от резерва),
обмен `slots`/`slots_ok` с резервом, раздел `reserve` документа
конфигурации шлюза (линк, состояние пересылки с номером переезда, адреса;
точка ключа кворума — раздел `quorum`, quorum/probes), взгляды шлюзов на
резерв из снимков (поле `rsv`),
Т-РУ18 «шлюз не на связи с резервом».

Тело — в модуле агента `awgbot.agent.reserve.session.gwside`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.session import gwside as _m
from awgbot.domain.services.reserve import _wire

# набор адресов Telegram — постоянный кортеж: берётся при импорте (посредник позднего имени не перебирается)
_wire.inject(_m, {
    'TG_OUT4': ('awgbot.infra.nftguard.common', 'TG_OUT4'),
    'timeutil': ('awgbot.util', 'timeutil'),
    'wgkeys': ('awgbot.util', 'wgkeys'),
})
_wire.late(_m, {
    'nftguard': ('awgbot.infra', 'nftguard'),
    'own_host': ('awgbot.domain.services.selfhost', 'own_host'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveGwSideMixin = _wire.mixin('ReserveGwSideMixin', _m, '',
    methods=(
        'reserve_gw_links', '_reserve_gw_slots', 'reserve_slots_body', 'reserve_slots_sent',
        'reserve_slots_ok_in', 'gwcfg_reserve', 'reserve_gw_state', 'reserve_gateway_views',
        'reserve_gw_links_tick',
    ),
)
sys.modules[__name__] = _m

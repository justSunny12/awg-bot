"""offer.py — часть пакета rfpeer: сторона транзитного сервера.

Тело — в модуле агента `awgbot.agent.reserve.rfpeer.offer`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.rfpeer import offer as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'rfp': ('awgbot.infra.routing', 'rfpeer'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'boot_id': ('awgbot.domain.gwsnapshot', 'boot_id'),
    'delta': ('awgbot.agent.traffic.model', 'delta'),
    'rfacct': ('awgbot.infra', 'rfacct'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'slotpolicy': ('awgbot.infra.routing', 'slots'),
})
_m.ReserveRfOfferMixin = _wire.mixin('ReserveRfOfferMixin', _m, '',
    methods=(
        'reserve_rf_offer', 'reserve_rfp_st_part', 'reserve_rfpeer_tick', '_rf_offer_sync',
        '_rf_file_sync', '_rf_firewall_refresh', '_rf_peer_use_sync', 'reserve_rf_peer_counters',
        '_rf_peer_episode_advance', '_rf_peer_episode_bytes', 'reserve_rf_peer_episode',
        'reserve_rfpeer_offer_now', 'reserve_rfpeer_drop',
    ),
    statics=(
        '_rf_peer_episode_sum',
    ),
)
sys.modules[__name__] = _m

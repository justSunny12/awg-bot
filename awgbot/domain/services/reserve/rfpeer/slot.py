"""slot.py — часть пакета rfpeer: сторона просящего — виртуальный слот «шлюзы второго».

Тело — в модуле агента `awgbot.agent.reserve.rfpeer.slot`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.rfpeer import slot as _m
from awgbot.domain.services.reserve import _wire

# имя линка пары — значение модуля хоста при импорте (прежде `RF_PEER_IF = rfp.PAIR_IF`)
_wire.inject(_m, {
    'RF_PEER_IF': ('awgbot.infra.routing.rfpeer', 'PAIR_IF'),
    'models': ('awgbot.agent', 'models'),
    'rfp': ('awgbot.infra.routing', 'rfpeer'),
    'routing': ('awgbot.infra', 'routing'),
    'slotpolicy': ('awgbot.infra.routing', 'slots'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveRfSlotMixin = _wire.mixin('ReserveRfSlotMixin', _m, '',
    methods=(
        'rt_peer_slot', '_rf_pair_alive', 'reserve_rf_slot_sync', '_rf_allowed_narrow',
        '_rf_slot_policy', '_rf_own_alive', '_rf_min_interval_until', '_rf_slot_gone',
        '_rf_gw_title', 'reserve_rf_no_backup_code', 'reserve_rf_no_backup_why',
    ),
    statics=(
        'rt_is_peer_slot',
    ),
)
sys.modules[__name__] = _m

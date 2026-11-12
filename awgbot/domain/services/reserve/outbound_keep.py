"""outbound_keep.py — часть пакета reserve (см. __init__): «мои пользователи» —
приём у резерва сорвался после того, как его процесс открытия сменил мою запись
DNS на резерв (сторона резерва — inbound_keep).

Тело — в модуле агента `awgbot.agent.reserve.move.outbound_keep`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.move import outbound_keep as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
})
_wire.late(_m, {
    'rk': ('awgbot.domain.notices', 'reserve_keep'),
    'rn': ('awgbot.domain.notices', 'reserve'),
})
_m.ReserveOutKeepMixin = _wire.mixin('ReserveOutKeepMixin', _m, '',
    methods=(
        'reserve_keep_st_in', 'reserve_rec_back_mark', 'reserve_rec_back_settle', '_rec_back_switch',
    ),
)
sys.modules[__name__] = _m

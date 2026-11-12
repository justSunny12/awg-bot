"""epoch.py — часть пакета journal (см. __init__): эпоха линии данных.

Тело — в модуле агента `awgbot.agent.reserve.journal.epoch`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.journal import epoch as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'schema_too_old': ('awgbot.util.rsvjrn', 'schema_too_old'),
})
_m.ReserveEpochMixin = _wire.mixin('ReserveEpochMixin', _m, '',
    methods=(
        'reserve_following', '_following_the_guest', '_follow_wanted', '_webhook_says_away',
        '_webhook_word_spent', '_webhook_remainder', '_quorum_rules_home', '_quorum_decides',
        '_peer_alive', '_peer_serving_after_home', 'reserve_epoch_sync', '_epoch_sync_locked',
        '_guest_point', '_follow_point_locked', 'reserve_follow_point_check', 'reserve_epoch_check',
    ),
)
sys.modules[__name__] = _m

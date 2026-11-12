"""fence.py — часть пакета quorum (см. __init__): решения лидера — лишение
кворума и возврат к лидерству через журнал (`jrn_fence`/`jrn_unfence`),
старт без права записи, принятие чужой эпохи по пробе (`jrn_adopt`),
плановая пауза (`qpause`), загородка бота.

Тело — в модуле агента `awgbot.agent.reserve.quorum.fence`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import fence as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'timeutil': ('awgbot.util', 'timeutil'),
})
# Перечень слов приёма прежде брался импортом внутри функции. Посредник «в момент обращения» годится
# только модулю и функции, а здесь проверка `in`: значение ставится при импорте — перечень постоянный.
_wire.inject(_m, {
    'HOSTING': ('awgbot.domain.services.reserve.state', 'HOSTING'),
})
_wire.late(_m, {
    'epoch_sane': ('awgbot.domain.services.reserve.journal.ship', 'epoch_sane'),
    'rn': ('awgbot.domain.notices', 'reserve'),
    'rsvactions': ('awgbot.runtime', 'rsvactions'),
})
_m.ReserveQuorumFenceMixin = _wire.mixin('ReserveQuorumFenceMixin', _m, '',
    methods=(
        'reserve_quorum_fenced', 'reserve_quorum_barred', '_quorum_jrn_fenced',
        'reserve_quorum_fence_apply', 'reserve_quorum_unfence_if_off', 'reserve_quorum_unfence_unpaired',
        '_quorum_fence_episode_close',
        '_quorum_peer_says_not_hosting',
        'reserve_quorum_adopt',
        '_quorum_adopt_fork', 'reserve_quorum_adopted', '_quorum_peer_idle_fact',
        '_quorum_adopted_idle_fact', 'reserve_quorum_pause_actions',
        'reserve_quorum_pause_cancel_sync', 'reserve_quorum_pause_sync',
    ),
)
sys.modules[__name__] = _m

"""quorum_disk.py — часть пакета reserve агента (см. __init__): кворум резерва на
шлюзе — что голосующий держит на диске (quorum.json) между перезапусками
агента (вынесено из quorum): известная эпоха линии (`e_known` — факт) и
поднятая по `qtake` (`e_take` — отдельно, её снимают `qrel` и `state{idle}`),
скачок эпохи далеко вперёд не принимается (EPOCH_STEP_MAX); обязательства
«нет» (`pledges`) со сроком по отметке; отданная кандидату точка ключа
кворума (`qneed` → `qshare`, отметка `point_given` и `share_given_at` в
reserve.json — Т-РА5); слова кандидата до создания голосующего.

Тело — в модуле агента `awgbot.agent.gw.reserve.quorum_disk`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import quorum_disk as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Voter': ('awgbot.util.quorum.voter', 'Voter'),
    'log': ('awgbot.domain.gateway.base', 'log'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_m.GatewayQuorumDiskMixin = _wire.mixin('GatewayQuorumDiskMixin', _m, '',
    methods=(
        '_quorum_epoch_known', '_quorum_epoch_sane', '_quorum_epoch_in', '_quorum_epoch_settle',
        '_quorum_take_persist', '_quorum_take_unpersist', '_quorum_epoch_persist',
        '_quorum_word_without_voter', '_quorum_need_in', '_pledge_store', '_pledge_restore',
    ),
)
sys.modules[__name__] = _m

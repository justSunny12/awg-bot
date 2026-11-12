"""quorum_doc.py — часть пакета reserve агента (см. __init__): кворум резерва на
шлюзе — раздел `quorum` документа конфигурации (файл `/var/lib/awg-gw/quorum.json`,
0600), его приём и снятие, интерфейсы зондов (`awgq<l>h` всегда, `awgq<l>r` —
пока пользователи основы у резерва) и цифры лидера (вынесено из quorum: там
пробы, взгляды и слова кандидата). Свои отметки хода (`_KEEP_KEYS`) новый
документ не стирает; точка прежнего поколения (`point_prev`) живёт до следующей
смены.

Тело — в модуле агента `awgbot.agent.gw.reserve.quorum_doc`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import quorum_doc as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Timing': ('awgbot.util.quorum.timing', 'Timing'),
    'jsonfile': ('awgbot.util', 'jsonfile'),
    'log': ('awgbot.domain.gateway.base', 'log'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'gwcfg': ('awgbot.domain', 'gwcfg'),
    'quoprobe': ('awgbot.infra', 'quoprobe'),
})
_m.GatewayQuorumDocMixin = _wire.mixin('GatewayQuorumDocMixin', _m, '',
    methods=(
        'quorum_section', 'quorum_present', 'quorum_print', 'quorum_apply', 'quorum_remove',
        'quorum_probe_ifaces', '_primary_away', 'quorum_runtime_plan', 'quorum_timing',
        'quorum_my_node',
    ),
    statics=(
        '_conf_addrs',
    ),
)
sys.modules[__name__] = _m

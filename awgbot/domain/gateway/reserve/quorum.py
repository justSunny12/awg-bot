"""quorum.py — часть пакета reserve агента (см. __init__): кворум резерва на
шлюзе — раздел `quorum` документа конфигурации (файл
`/var/lib/awg-gw/quorum.json`, 0600: линия, поколение, состав, порог, конфиги
зондов к основе и к клону, точка, эпоха), интерфейсы зондов в пространстве
`awg-quo` (скрипт install/quorum-probe-setup.sh через infra/quoprobe), пробы
и взгляд голосующего (правило `util/quorum/voter`), `qview` резерву по
гостевому каналу и своему серверу по каналу конфигурации, строка панели
(Т-К17) и поле `quo` снимка.

Тело — в модуле агента `awgbot.agent.gw.reserve.quorum`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import quorum as _m
from awgbot.domain.gateway.reserve.quorum_disk import GatewayQuorumDiskMixin
from awgbot.domain.gateway.reserve.quorum_doc import GatewayQuorumDocMixin
from awgbot.domain.gateway.reserve.quorum_view import GatewayQuorumViewMixin
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    'Probe': ('awgbot.util.quorum.probe', 'Probe'),
    'Reply': ('awgbot.util.quorum.probe', 'Reply'),
    'Voter': ('awgbot.util.quorum.voter', 'Voter'),
    'log': ('awgbot.domain.gateway.base', 'log'),
    'timeutil': ('awgbot.util', 'timeutil'),
})
_wire.late(_m, {
    'quoprobe': ('awgbot.infra', 'quoprobe'),
})
_own = _wire.mixin('GatewayQuorumMixin', _m, 'Кворум на шлюзе: раздел документа и зонды (quorum_doc), эпоха, обязательства и точка на',
    methods=(
        'quorum_probes_apply', 'quorum_tick', 'quorum_reply_in', 'quorum_probe_unsent',
        '_quorum_view_changed', 'quorum_guest_in', '_quorum_asked', '_quorum_qview_now',
    ),
    props=(
        '_gw_qvoters',
    ),
    consts=(
        '_QUO_STORE',
    ),
)
# Прежний класс наследовал свои части (раздел документа, диск, взгляд): тот же порядок баз и те же
# имена в его собственном словаре — голая примесь в тестах и на стенде получает части, как прежде.
_m.GatewayQuorumMixin = type('GatewayQuorumMixin', (GatewayQuorumDocMixin, GatewayQuorumDiskMixin, GatewayQuorumViewMixin),
                             {k: v for k, v in vars(_own).items() if k not in ('__dict__', '__weakref__')})
del _own
sys.modules[__name__] = _m

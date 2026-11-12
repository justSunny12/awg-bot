"""quorum_view.py — часть пакета reserve агента (см. __init__): кворум резерва на
шлюзе — свой взгляд зонда на сервер AWG, строка панели (Т-К17) и поле `quo`
снимка (вынесено из quorum).

Тело — в модуле агента `awgbot.agent.gw.reserve.quorum_view`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import quorum_view as _m
from awgbot.domain.services.reserve import _wire

_m.GatewayQuorumViewMixin = _wire.mixin('GatewayQuorumViewMixin', _m, '',
    methods=(
        'quorum_own_view', 'quorum_panel_view', 'quorum_snapshot',
    ),
)
sys.modules[__name__] = _m

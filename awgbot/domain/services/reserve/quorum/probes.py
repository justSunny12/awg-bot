"""probes.py — часть пакета quorum (см. __init__): пиры-зонды и второй адрес
на интерфейсе AWG основы (`rsv_probes`), конфиги зондов голосующим — второму
серверу (`qprobe`) и своим шлюзам (раздел `quorum` документа), свои
интерфейсы зондов в пространстве `awg-quo`.

Тело — в модуле агента `awgbot.agent.reserve.quorum.probes`: функции модуля. Здесь из них собирается прежний
класс-примесь, а сам прежний путь отдаёт тот же объект модуля — подмена атрибута модуля
в тестах и на стенде доходит до тела.
"""
from __future__ import annotations

import sys

from awgbot.agent.reserve.quorum import probes as _m
from awgbot.domain.services.reserve import _wire

_wire.inject(_m, {
    '_LOCK': ('awgbot.domain.services.reserve.state', '_LOCK'),
    'timeutil': ('awgbot.util', 'timeutil'),
    'wgkeys': ('awgbot.util', 'wgkeys'),
})
_wire.late(_m, {
    'awg': ('awgbot.infra', 'awg'),
    'quoprobe': ('awgbot.infra', 'quoprobe'),
    'wgconf': ('awgbot.util', 'wgconf'),
})
_m.ReserveQuorumProbesMixin = _wire.mixin('ReserveQuorumProbesMixin', _m, '',
    methods=(
        'reserve_probes', '_quorum_server_obf', '_quorum_server_pubkey', '_quorum_server_port',
        'reserve_probes_refresh', 'reserve_probe_peers_sync', 'reserve_probe_conf',
        'reserve_qprobe_body', 'reserve_qprobe_sent', 'reserve_qprobe_in', '_quorum_peer_hosts',
        'gwcfg_quorum', 'reserve_quorum_probe_ifaces', 'reserve_probes_apply', 'reserve_quorum_drop',
    ),
)
sys.modules[__name__] = _m

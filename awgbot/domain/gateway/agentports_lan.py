"""
agentports_lan.py — порты VPN-транзита шлюза (`agent/gw/lan`) над прежним слоем.

Все — общие, из `agentports_host.py`: шаги через объект сервисов (в том числе
состояние канала `channel`), база, память, фасад обвязки, файлы хоста.
"""
from __future__ import annotations

from awgbot.domain.gateway import agentports_host as hostports


def ports(services):
    from awgbot.agent.gw.lan.ops import Ports
    return Ports(hooks=services, db=hostports.db(services), mem=hostports.Memory(services), guard=hostports.Guard(),
                 files=hostports.Files(), kinds=hostports.Kinds(), times=hostports.times(), conf=hostports.conf)

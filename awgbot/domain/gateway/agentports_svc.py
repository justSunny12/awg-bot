"""
agentports_svc.py — порты сервисов соседних сетей на шлюзе (`agent/gw/svc`) над прежним слоем.

Общие — из `agentports_host.py`. Сборка файла dnsmasq получателя —
`domain/gwservices.render_dnsmasq` по имени в момент вызова: её подменяют
тесты, и подмена должна доходить до модуля.
"""
from __future__ import annotations

from awgbot.domain.gateway import agentports_host as hostports


class Dnsmasq:
    def render(self, items, own_nets, digest):
        from awgbot.domain import gwservices
        return gwservices.render_dnsmasq(items, own_nets, digest)


def ports(services):
    from awgbot.agent.gw.svc.ops import Ports
    return Ports(hooks=services, db=hostports.db(services), mem=hostports.Memory(services), guard=hostports.Guard(),
                 files=hostports.Files(), kinds=hostports.Kinds(), times=hostports.times(), dnsmasq=Dnsmasq())

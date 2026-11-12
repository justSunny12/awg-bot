"""probenet — блок адресов пиров-зондов кворума переехал в
`awgbot/common/probenet.py` (только стандартная библиотека: его знают обе роли
и обе версии кода). Здесь — прежнее имя для импортов прежнего процесса и
тестов: те же объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.probenet import (MAX_SLOT, PROBE_NET, iface_addrs, in_block, is_probe, line_net, node_addr,
                                    node_of_addr, other_side, overlaps, peer_is_probe, primary_addr, responder_addr,
                                    responder_cidr, rule_on, user_nets, values)
from awgbot.common.probenet import _ADDRESS, _at, _route_in_block, _value  # noqa: F401

__all__ = ["MAX_SLOT", "PROBE_NET", "iface_addrs", "in_block", "is_probe", "line_net", "node_addr", "node_of_addr",
           "other_side", "overlaps", "peer_is_probe", "primary_addr", "responder_addr", "responder_cidr", "rule_on",
           "user_nets", "values"]

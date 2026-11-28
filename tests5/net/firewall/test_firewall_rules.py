"""Правила операций `firewall`, перечень того, что исполняет каждая роль, и события модуля в каталоге.

Цена ошибки: включение фильтра или правка списка, открытые пользователю, — чужой человек закрывает
администратору SSH или открывает его всем; события модуля в каталоге не те — бот получает запись без шаблона.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADMINS, ON_HOST, TERMINAL
from awgbot.agent.firewall import api as firewall_api
from tests5.kit.events import shipped
from tests5.net._rules import Want, problems

INBOUND = {
    "filter": Want("read", ADMINS),
    "enabled": Want("read"),
    "resolved": Want("read", ADMINS),
    "rivals": Want("read", ADMINS),
    "enable": Want("act", ADMINS, ON_HOST),
    "disable": Want("act", ADMINS, ON_HOST),
    "allow_add": Want("act", ADMINS, ON_HOST),
    "allow_remove": Want("act", ADMINS, ON_HOST),
    "ssh_port_put": Want("act"),
}
TABLE = {
    "table": Want("read", ADMINS),
    "sync": Want("act", ADMINS, TERMINAL),
    "open_ports_put": Want("act", ADMINS, TERMINAL),
}


def test_every_operation_of_the_server_contract_has_the_rule_named_by_the_contract():
    assert problems("firewall", firewall_api.Api, {**INBOUND, **TABLE}) == []


def test_the_inbound_half_alone_is_what_the_gateway_side_serves():
    """Шлюз исполняет половину «вход» (`gw.sshaccess`) теми же правилами — одно правило на две роли."""
    assert problems("firewall", firewall_api.Inbound, INBOUND) == []


def test_each_role_serves_exactly_its_half():
    assert firewall_api.SERVED == {"server": frozenset(INBOUND) | frozenset(TABLE), "gateway": frozenset(INBOUND)}


def test_the_module_owns_exactly_the_open_event():
    cat = shipped()
    own = sorted(n for n in cat.names() if cat.owner(n) == "agent.firewall")
    assert own == ["evt_firewall_ssh_open_to_all"]



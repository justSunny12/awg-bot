"""Правила операций `firewall`, перечень того, что исполняет каждая роль, события модуля в каталоге и пределы,
которые модуль делит со службой хоста.

Цена ошибки: включение фильтра или правка списка, открытые пользователю, — чужой человек закрывает
администратору SSH или открывает его всем; проба входа из чата (где связь не зависит от SSH) — лишний шаг
там, где он не нужен; предпросмотр из чата — текст таблицы уходит в Telegram; гостевой экземпляр собирает
таблицу и ставит её на хост резерва; срок пробы шире пределов службы хоста — отказ в момент, когда
администратор уже сузил список.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADMINS, ON_HOST, TERMINAL
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall import model as firewall_model
from awgbot.core.fw import model as fw_model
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
    "preview": Want("read", ADMINS, TERMINAL),
    "trial": Want("read", ADMINS),
    "last": Want("read", ADMINS),
    "relay": Want("read"),
    "sync": Want("act", ADMINS, TERMINAL),
    "open_ports_put": Want("act", ADMINS, TERMINAL),
    "trial_start": Want("act", ADMINS, TERMINAL),
    "confirm": Want("act", ADMINS, ON_HOST),
    "rollback": Want("act", ADMINS, ON_HOST),
}


def test_every_operation_of_the_server_contract_has_the_rule_named_by_the_contract():
    assert problems("firewall", firewall_api.Api, {**INBOUND, **TABLE}) == []


def test_the_inbound_half_alone_is_what_the_gateway_side_serves():
    """Шлюз исполняет половину «вход» (`gw.sshaccess`) теми же правилами — одно правило на две роли."""
    assert problems("firewall", firewall_api.Inbound, INBOUND) == []


def test_each_role_serves_exactly_its_half():
    assert firewall_api.SERVED == {"server": frozenset(INBOUND) | frozenset(TABLE), "gateway": frozenset(INBOUND),
                                   "guest": frozenset()}


def test_the_module_owns_exactly_the_four_trial_and_open_events():
    cat = shipped()
    own = sorted(n for n in cat.names() if cat.owner(n) == "agent.firewall")
    assert own == ["evt_firewall_applied_unconfirmed", "evt_firewall_change_confirmed", "evt_firewall_rolled_back",
                   "evt_firewall_ssh_open_to_all"]
    assert cat.variants("evt_firewall_rolled_back") == ("expired", "cut", "cancelled")


def test_the_trial_term_is_within_the_bounds_of_the_host_service():
    assert (firewall_model.TRY_MIN, firewall_model.TRY_MAX) == (fw_model.TRY_MIN, fw_model.TRY_MAX)
    assert fw_model.TRY_MIN <= firewall_model.TRIAL_DEFAULT <= fw_model.TRY_MAX


def test_the_list_of_the_trial_events_takes_every_entry_the_list_takes():
    """Список входа принимает имя хоста и адрес IPv6 (`firewall.model.Entry`), а события пробы несут список
    целиком: поле, принимающее только IPv4, роняет выпуск начала и итога пробы с таким списком, и
    администратор не получает кнопку «✅ Подтвердить» — проба откатывается сама."""
    cat = shipped()
    from awgbot.proto.events_types import fits
    entries = ["192.0.2.10", "198.51.100.0/24", "2001:db8::10", "2001:db8:1::/48", "vpn.example.org"]
    for name in ("evt_firewall_applied_unconfirmed", "evt_firewall_change_confirmed"):
        for field in ("allow", "was"):
            kind = cat.fields(name)[field]
            assert fits(kind, entries), f"{name}.{field} ({kind}) не принимает имя хоста или IPv6 из списка входа"

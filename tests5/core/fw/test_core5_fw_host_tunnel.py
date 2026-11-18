"""Постоянное правило входа по SSH из туннеля в таблице хоста — в обеих её формах (с фильтром
входа и «только NAT»): установленные соединения, затем устройства администратора, затем
туннельные адреса списка входа, затем отказ остальному туннелю — на портах правила
(`tunnel_ssh_ports`, пусто — порт таблицы).

Проверяется по смыслу: что ядро сделает с новым соединением (`_verdict`), и порядок правил
цепочки `input` в тексте, который служба хоста отдала nft.

Цена ошибки: правило только в форме «с фильтром» — на новой установке (фильтр выключен) к
sshd из туннеля пускают всех пользователей VPN; туннельный адрес списка после правила отказа
— внесённое в список устройство не пускают; правило после списка снаружи — сеть списка, что
содержит подсеть пользователей (`10.0.0.0/8`), тихо открывает и туннель; правило без порта
sshd, разошедшегося с портом таблицы, — при выключенном фильтре этот порт открыт из туннеля
всем; правило, рвущее идущие сеансы, — первая постановка после обновления обрывает SSH
администратора; запись `tunnel_ssh4` вне подсетей туннеля, принятая молча, — дыра или мёртвая
строка, о которой никто не узнает.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.core.fw.model import HostPut

from tests5.core.fw import _make
from tests5.core.fw._make import GUARD
from tests5.core.fw._verdict import Packet, input_chain, verdict, walk

TUN = "awg0"
ADMIN, LISTED, OTHER_USER = "10.8.1.2", "10.8.1.7", "10.8.1.50"
OUTSIDER_LISTED, OUTSIDER = "203.0.113.7", "198.51.100.1"
FORMS = {"filter": replace(_make.SPEC, tunnel_ssh4=(LISTED,), filter=True),
         "nat-only": replace(_make.SPEC, tunnel_ssh4=(LISTED,), filter=False)}


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


def _put(core_as, nft, spec):
    assert core_as("agent").call("fw.host_put", spec=spec).changed is True
    return nft.table(GUARD)


def _v(table, src, port=2222, iif=TUN):
    return verdict(table, Packet(src, port, iif))


@pytest.mark.parametrize("form", FORMS)
def test_from_the_tunnel_only_admin_devices_and_listed_tunnel_addresses_reach_sshd(core_system, core_as, nft, form):
    table = _put(core_as, nft, FORMS[form])
    assert _v(table, ADMIN) == "accept", "устройство администратора не пускают из туннеля"
    assert _v(table, LISTED) == "accept", "туннельный адрес списка входа не пускают"
    assert _v(table, OTHER_USER) == "drop", f"пользователь VPN пускается к sshd в форме {form}"
    assert _v(table, "10.8.1.51", iif="awg1") == "drop", "отказ туннелю — по адресам, не по интерфейсу"


@pytest.mark.parametrize("form", FORMS)
def test_the_rule_comes_first_in_input_after_established_connections(core_system, core_as, nft, form):
    table = _put(core_as, nft, FORMS[form])
    chain = input_chain(table)
    rules = table["chains"][chain]["rules"]
    # правила к sshd (порт таблицы); `@tunnel_nets4` стоит и в правилах DNS из туннеля — они не к sshd
    pos = {name: next((i for i, r in enumerate(rules) if f"@{name}" in r and "2222" in r), None)
           for name in ("tunnel_admin4", "tunnel_ssh4", "tunnel_nets4")}
    est = next((i for i, r in enumerate(rules) if "ct state" in r and "established" in r and "accept" in r), None)
    assert None not in pos.values() and est is not None, rules
    assert est < pos["tunnel_admin4"] < pos["tunnel_ssh4"] < pos["tunnel_nets4"], rules
    assert "drop" in rules[pos["tunnel_nets4"]].split(), rules[pos["tunnel_nets4"]]
    ssh_rules = [i for i, r in enumerate(rules) if "2222" in r and i not in pos.values()]
    assert all(i > pos["tunnel_nets4"] for i in ssh_rules), f"правила к sshd раньше правила туннеля: {rules}"
    sets = table["sets"]
    assert "tunnel_admin4" in sets and "tunnel_ssh4" in sets, f"наборы правила не объявлены в форме {form}"
    assert sets["tunnel_ssh4"]["elems"] == [LISTED]


def test_the_filter_form_keeps_its_outside_list_on_the_table_port_only(core_system, core_as, nft):
    table = _put(core_as, nft, FORMS["filter"])
    assert table["chains"][input_chain(table)]["policy"] == "drop"
    assert _v(table, OUTSIDER_LISTED, iif="eth0") == "accept"
    assert _v(table, OUTSIDER, iif="eth0") == "drop"
    assert _v(table, OUTSIDER_LISTED, port=22, iif="eth0") == "drop", "список снаружи открыл не только порт таблицы"


def test_an_outside_network_covering_the_tunnel_opens_nothing_from_the_tunnel(core_system, core_as, nft):
    table = _put(core_as, nft, replace(FORMS["filter"], ssh_allow4=("10.0.0.0/8",)))
    assert _v(table, OTHER_USER) == "drop", "сеть списка снаружи, содержащая туннель, открыла его"
    assert _v(table, "10.20.0.5", iif="eth0") == "accept"


def test_the_nat_only_form_always_has_an_accepting_input_and_leaves_other_ports_alone(core_system, core_as, nft):
    table = _put(core_as, nft, FORMS["nat-only"])
    assert table["chains"][input_chain(table)]["policy"] == "accept"
    assert _v(table, OUTSIDER, iif="eth0") == "accept", "форма «только NAT» закрыла вход снаружи"
    assert _v(table, OTHER_USER, port=80) == "accept", "правило туннеля тронуло прочие порты хоста"
    assert _v(table, OTHER_USER, port=51820) == "accept"


@pytest.mark.parametrize("form", FORMS)
def test_the_rule_covers_every_port_it_names_and_only_them(core_system, core_as, nft, form):
    """Порт таблицы и порты, которые слушает sshd: при разошедшемся порте sshd оба закрыты от
    пользователей туннеля и открыты устройствам администратора."""
    table = _put(core_as, nft, replace(FORMS[form], tunnel_ssh_ports=(2222, 22)))
    for port in (2222, 22):
        assert _v(table, OTHER_USER, port=port) == "drop", f"порт {port} открыт пользователю туннеля"
        assert _v(table, ADMIN, port=port) == "accept"
        assert _v(table, LISTED, port=port) == "accept"
    if form == "nat-only":
        assert _v(table, OTHER_USER, port=2200) == "accept"


@pytest.mark.parametrize("form", FORMS)
def test_without_rule_ports_the_rule_is_on_the_table_port(core_system, core_as, nft, form):
    table = _put(core_as, nft, replace(FORMS[form], ssh_port=2200, tunnel_ssh_ports=()))
    assert _v(table, OTHER_USER, port=2200) == "drop"
    assert _v(table, ADMIN, port=2200) == "accept"
    if form == "nat-only":
        assert _v(table, OTHER_USER, port=2222) == "accept", "без перечня портов правило встало не на порт таблицы"


@pytest.mark.parametrize("form", FORMS)
def test_established_sessions_from_the_tunnel_are_not_cut(core_system, core_as, nft, form):
    table = _put(core_as, nft, FORMS[form])
    rules = table["chains"][input_chain(table)]["rules"]
    first_tunnel = next(i for i, r in enumerate(rules) if "@tunnel_" in r)
    assert any("established" in r and "accept" in r for r in rules[:first_tunnel]), rules


def test_without_tunnel_subnets_there_is_no_rule(core_system, core_as, nft):
    spec = replace(FORMS["nat-only"], tunnel_nets4=(), tunnel_ssh4=(), tunnel_admin4=())
    table = _put(core_as, nft, spec)
    rules = [r for c in table["chains"].values() for r in c["rules"]]
    assert not [r for r in rules if "@tunnel_nets4" in r and "drop" in r.split()], rules


def test_two_tunnel_subnets_are_both_guarded(core_system, core_as, nft):
    spec = replace(FORMS["nat-only"], tunnel_nets4=("10.8.1.0/24", "10.8.2.0/24"), tunnel_ssh4=("10.8.2.9",))
    table = _put(core_as, nft, spec)
    assert _v(table, "10.8.2.50") == "drop" and _v(table, "10.8.2.9") == "accept"
    assert _v(table, OTHER_USER) == "drop"


def test_a_listed_tunnel_subnet_inside_the_tunnel_is_accepted(core_system, core_as, nft):
    table = _put(core_as, nft, replace(FORMS["filter"], tunnel_ssh4=("10.8.1.16/28",)))
    assert _v(table, "10.8.1.20") == "accept" and _v(table, "10.8.1.40") == "drop"


BAD_TUNNEL = [("2001:db8::1",), ("10.9.0.5",), ("10.8.0.0/16",), ("0.0.0.0/0",), ("10.8.1.7/33",), ("x",)]


@pytest.mark.parametrize("op", ["fw.host_put", "fw.host_try", "fw.host_render"])
@pytest.mark.parametrize("bad", BAD_TUNNEL, ids=[b[0] for b in BAD_TUNNEL])
def test_a_tunnel_entry_not_ipv4_or_not_wholly_inside_the_tunnel_is_invalid(core_system, core_as, nft, op, bad):
    agent = core_as("agent")
    if op == "fw.host_try":
        agent.call("fw.host_put", spec=_make.SPEC)
    before = nft.changes()
    spec = replace(_make.SPEC, tunnel_ssh4=bad)
    args = dict(spec=spec, seconds=60) if op == "fw.host_try" else dict(spec=spec)
    err = agent.refused(op, **args)
    assert err.name == "invalid", err
    assert nft.changes() == before, f"{op} с записью {bad} тронул ядро"


def test_the_accepted_spec_names_the_rule_fields_for_the_terminal(core_system, core_as, nft):
    """Шаг S8 снимает прежние ворота SSH, только когда принятая спецификация есть и несёт правило."""
    spec = replace(FORMS["nat-only"], tunnel_ssh_ports=(2222, 22))
    core_as("agent").call("fw.host_put", spec=spec)
    got = core_as("cli").call("fw.host_accepted")
    assert (got.tunnel_nets4, got.tunnel_admin4, got.tunnel_ssh4, got.tunnel_ssh_ports) == \
        (("10.8.1.0/24",), (ADMIN,), (LISTED,), (2222, 22)), got


def test_the_trial_carries_the_same_rule(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.host_put", spec=FORMS["nat-only"])
    agent.call("fw.host_try", spec=replace(FORMS["nat-only"], filter=True, ssh_allow4=("198.51.100.9/32",)),
               seconds=120)
    table = nft.table(GUARD)
    assert _v(table, OTHER_USER) == "drop" and _v(table, ADMIN) == "accept" and _v(table, LISTED) == "accept"
    agent.call("fw.host_try_end")


def test_render_shows_the_rule_in_both_forms(core_system, core_as, nft):
    from tests5.core.fw import _nftscript as S
    for spec in FORMS.values():
        text = core_as("agent").call("fw.host_render", spec=spec)
        table = S.run({"tables": {}, "handle": 1}, text)["tables"][GUARD]
        assert _v(table, OTHER_USER) == "drop" and _v(table, LISTED) == "accept", spec.filter


def test_changing_only_the_listed_tunnel_addresses_is_another_table(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.host_put", spec=FORMS["nat-only"])
    assert agent.call("fw.host_put", spec=replace(FORMS["nat-only"], tunnel_ssh4=())) == HostPut(True, False)
    assert _v(nft.table(GUARD), LISTED) == "drop", "снятый из списка туннельный адрес пускают"


def test_the_walk_saw_every_rule_on_the_tunnel_path(core_system, core_as, nft):
    """Проход по цепочке понял все правила до вердикта для пакетов туннеля — иначе вердикты выше
    могли бы держаться на правиле, которое проход пропустил."""
    for spec in FORMS.values():
        table = _put(core_as, nft, spec)
        for src in (ADMIN, LISTED, OTHER_USER):
            w = walk(table, input_chain(table), Packet(src, 2222, TUN))
            assert not [r for r in w.unknown if "2222" in r or "@tunnel" in r], w.unknown

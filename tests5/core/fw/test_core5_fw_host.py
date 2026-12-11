"""Таблица файервола хоста `inet awg_bot_guard`: принятая постановка (`host_put`), чтения
(`host_state`, `host_set`, `host_accepted`); текст таблицы — чистой функцией `render`, без операции.

Цена ошибки — запертый сервер или фильтр, который тихо не стоит: текст, ушедший в ядро без
проверки, — ядро отвергает его посреди транзакции и сервер остаётся без таблицы; отказ ядра, после которого файл загрузки уже новый, — после перезагрузки встаёт таблица,
которую ядро не приняло; та же таблица, переставленная на каждом такте агента, рвёт
счётчики и журнал.
"""
from __future__ import annotations

import ipaddress
import json
from dataclasses import replace

import pytest

from awgbot.core.fw.host import render as table
from awgbot.core.fw.model import HostNote, HostPut, HostState, SetLive

from tests5.core.fw import _make
from tests5.core.fw import _nftscript as S
from tests5.core.fw._make import GUARD, NFT_CONF, OTHER, SPEC
from tests5.kit.core import outcome
from tests5.kit.core.system import CORE_STATE

START = ("--no-block", "start", "awg-bot-guard.service")   # подъём юнита загрузки таблицы


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


@pytest.fixture()
def accepted(core_system, core_as, nft):
    """Принятая таблица SPEC стоит."""
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    return nft


def _allow4(nft):
    """Состав `ssh_allow4` в ядре — по нему видно, какая таблица стоит (принятая или пробная)."""
    elems = nft.set_elems(GUARD, "ssh_allow4")
    return None if elems is None else sorted(str(ipaddress.ip_network(e, strict=False)) for e in elems)


def _norm(nets):
    return sorted(str(ipaddress.ip_network(e, strict=False)) for e in nets)


# ── host_put ─────────────────────────────────────────────────────────────────
def test_the_first_put_checks_then_places_the_table_in_the_kernel_and_the_load_file(core_system, core_as, nft):
    got = core_as("agent").call("fw.host_put", spec=SPEC)
    assert got == HostPut(True), got
    [placed] = _make.placed(nft)
    assert placed in _make.checked(nft), "в ядро ушёл текст, которого nft -c не проверял"
    assert nft.loads()[0]["check"] is True, "первым шёл не nft -c"
    assert _allow4(nft) == ["203.0.113.7/32"]
    load = _make.load_file(core_system, placed)
    assert load is not None, "файла загрузки с поставленным текстом под /etc нет"
    assert core_system.mode(load) == 0o644, "файл загрузки читает служба nftables"


@pytest.mark.parametrize("conf", [None, "#!/usr/sbin/nft -f\nflush ruleset\ntable inet mine {\n}\n"])
def test_a_placement_leaves_the_shared_nftables_config_and_its_service_alone(core_system, core_as, nft, conf):
    """Загрузку при старте системы держит юнит поставки: общий конфиг пакета nftables служба хоста
    не пишет (его нет — не заводит), службу nftables не включает — ни первой постановкой, ни
    следующей, ни возвратом сверкой; systemctl зовётся только поднять свой юнит после первого файла."""
    if conf is not None:
        core_system.file(NFT_CONF, conf)
    agent = core_as("agent")
    agent.call("fw.host_put", spec=SPEC)
    agent.call("fw.host_put", spec=OTHER)
    nft.reboot()
    agent.call("fw.host_put", spec=OTHER)
    assert [c.args for c in core_system.calls("systemctl")] == [START]
    if conf is None:
        assert not core_system.exists(NFT_CONF), "служба хоста завела общий конфиг nftables"
    else:
        assert core_system.read(NFT_CONF).decode() == conf


def _starts(system):
    return [c.args for c in system.calls("systemctl") if c.args == START]


def test_the_first_load_file_starts_the_boot_unit_once(core_system, core_as, nft):
    """Установщик на первой установке юнит поднять не мог (файла не было): поднимает служба хоста —
    один раз, когда файл появился; следующие постановки юнит не трогают."""
    agent = core_as("agent")
    agent.call("fw.host_put", spec=SPEC)
    assert _starts(core_system) == [START]
    calls = core_system.calls()
    assert [c.prog for c in calls].index("systemctl") > max(i for i, c in enumerate(calls) if c.prog == "nft"), \
        "юнит поднят до загрузки таблицы в ядро"
    agent.call("fw.host_put", spec=OTHER)
    agent.call("fw.host_put", spec=SPEC)
    assert _starts(core_system) == [START]


def test_a_load_file_lost_and_placed_again_starts_the_boot_unit_again(core_system, core_as, accepted):
    core_system.remove(_make.load_file(core_system, _make.placed(accepted)[-1]))
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    assert _starts(core_system) == [START, START]


def test_a_refused_start_of_the_boot_unit_leaves_the_placement_done(core_system, core_as, nft):
    core_system.program("systemctl", code=1, err="Unit awg-bot-guard.service not found.\n")
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    assert _allow4(nft) == ["203.0.113.7/32"]
    assert _starts(core_system) == [START]
    assert core_as("agent").call("fw.host_state") == HostState(True, True, True, True)


def test_a_rejected_first_table_does_not_start_the_boot_unit(core_system, core_as, nft):
    nft.fail("load")
    core_as("agent").refused("fw.host_put", spec=SPEC)
    assert _starts(core_system) == []


def test_the_same_table_touches_nothing(core_system, core_as, accepted):
    before, files = accepted.changes(), core_system.tree("/etc")
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(False)
    assert accepted.changes() == before and core_system.tree("/etc") == files


@pytest.mark.parametrize("lost", ["kernel", "file"])
def test_the_same_table_lost_from_the_kernel_or_the_file_is_placed_again(core_system, core_as, accepted, lost):
    placed = _make.placed(accepted)[-1]
    if lost == "kernel":
        accepted.reboot()
    else:
        core_system.remove(_make.load_file(core_system, placed))
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    assert _allow4(accepted) == ["203.0.113.7/32"]
    assert _make.load_file(core_system, placed) is not None


def test_another_table_replaces_the_kernel_and_the_file(core_system, core_as, accepted):
    assert core_as("agent").call("fw.host_put", spec=OTHER) == HostPut(True)
    assert sorted(accepted.set_elems(GUARD, "tunnel_admin4")) == ["10.8.1.2", "10.8.1.3"]
    assert _make.load_file(core_system, _make.placed(accepted)[-1]) is not None
    assert core_as("agent").call("fw.host_accepted") == OTHER


def test_a_check_refusal_changes_nothing_and_the_accepted_stays(core_system, core_as, accepted):
    files = core_system.tree("/etc")
    accepted.fail("check")
    err = core_as("agent").refused("fw.host_put", spec=OTHER)
    assert err.name == "failed", err
    assert core_system.tree("/etc") == files, "файл загрузки тронут до согласия nft -c"
    assert accepted.set_elems(GUARD, "tunnel_admin4") == ["10.8.1.2"]
    assert core_as("agent").call("fw.host_accepted") == SPEC
    accepted.heal()
    assert core_as("agent").call("fw.host_put", spec=OTHER) == HostPut(True), "следующая попытка не прошла"


def test_a_kernel_refusal_gives_the_previous_load_file_back(core_system, core_as, accepted):
    old = _make.placed(accepted)[-1]
    files = core_system.tree("/etc")
    accepted.fail("load")
    err = core_as("agent").refused("fw.host_put", spec=OTHER)
    assert err.name == "failed", err
    assert core_system.tree("/etc") == files, "после отказа ядра файл загрузки не прежний"
    assert _make.load_file(core_system, old) is not None
    assert core_as("agent").call("fw.host_accepted") == SPEC


def test_a_kernel_refusal_of_the_first_put_leaves_no_load_file(core_system, core_as, nft):
    files = core_system.tree("/etc")
    nft.fail("load")
    assert core_as("agent").refused("fw.host_put", spec=SPEC).name == "failed"
    assert core_system.tree("/etc") == files
    assert core_as("agent").call("fw.host_accepted") is None


BAD = [("tunnel_ifs", ('awg"0',)), ("tunnel_ifs", ("awg0\nadd rule",)), ("wan_ifs", ("eth0}",)),
       ("ssh_allow4", ("10.0.0.0/33",)), ("ssh_allow4", ("2001:db8::/32",)), ("ssh_allow4", ("203.0.113.7 ",)),
       ("tunnel_nets4", ("10.8.1.0/24; drop",)),
       ("tunnel_admin4", ("10.8.1.2/32",)), ("admin_dns4", "10.8.1.300"),
       ("ssh_notes", (HostNote("dyn.example.org\n# x", ("203.0.113.9/32",)),))]


@pytest.mark.parametrize("field, value", BAD, ids=[f"{f}-{i}" for i, (f, _v) in enumerate(BAD)])
def test_a_spec_out_of_shape_is_invalid_before_the_host(core_system, core_as, nft, field, value):
    """Строка не по форме стала бы в тексте таблицы правилом nft от root."""
    spec = replace(SPEC, **{field: value})
    err = core_as("agent").refused("fw.host_put", spec=spec)
    assert err.name == "invalid", err
    assert nft.loads() == [] and nft.commands() == [], "спецификация не по форме дошла до nft"
    outcome.check_refusal(err)


def test_without_nft_the_put_is_unavailable(core_system, core_as):
    core_system.program("systemctl", out="")
    err = core_as("agent").refused("fw.host_put", spec=SPEC)
    outcome.assert_refusal(err, "unavailable", "program", program="nft")


def test_the_state_before_any_put_is_all_absent(core_system, core_as, nft):
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.host_state") == HostState(False, False, False, False)


def test_the_state_after_a_put_reports_table_file_and_masquerade(core_system, core_as, accepted):
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.host_state") == HostState(True, True, True, True)


def test_without_nat_the_state_says_no_masquerade(core_system, core_as, nft):
    core_as("agent").call("fw.host_put", spec=replace(SPEC, nat=False))
    state = core_as("agent").call("fw.host_state")
    assert state.table is True and state.nat is False, state


def test_a_load_file_edited_by_hand_reads_as_not_in_file(core_system, core_as, accepted):
    load = _make.load_file(core_system, _make.placed(accepted)[-1])
    core_system.file(load, core_system.read(load) + b"# edited\n")
    assert core_as("agent").call("fw.host_state").in_file is False


def test_a_lost_table_reads_as_not_in_the_kernel(core_system, core_as, accepted):
    accepted.reboot()
    state = core_as("cli").call("fw.host_state")
    assert state.table is False and state.accepted is True, state


def test_a_kernel_that_cannot_be_read_is_failed_not_no_table(core_system, core_as, accepted):
    accepted.fail("list")
    assert core_as("agent").refused("fw.host_state").name == "failed"


# ── host_set ───────────────────────────────────────────────────────────────────
def test_a_set_is_read_from_the_kernel(core_system, core_as, accepted):
    got = core_as("agent").call("fw.host_set", name="tunnel_nets4")
    assert got.present is True and _norm(got.elems) == ["10.8.1.0/24"], got
    accepted.edit_set(GUARD, "tunnel_admin4", ["10.8.1.2", "10.8.1.4"])
    got = core_as("cli").call("fw.host_set", name="tunnel_admin4")
    assert _norm(got.elems) == ["10.8.1.2/32", "10.8.1.4/32"], "чтение — со слов ядра, не принятой"


def test_a_set_without_the_table_is_not_present(core_system, core_as, nft):
    assert core_as("agent").call("fw.host_set", name="ssh_allow4") == SetLive(False, ())


def test_a_set_name_outside_the_list_is_refused_by_the_wire(core_system, core_as, accepted):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("fw.host_set", {"name": "blocked4"})
    assert getattr(e.value, "name", None) == "invalid", e.value


def test_the_table_has_no_prerouting_and_only_its_own_chains(core_system, core_as, nft):
    """Цепочка, которую никто не наполняет, — хук в ядре на каждом пакете; в таблице — только три свои."""
    core_as("agent").call("fw.host_put", spec=SPEC)
    assert sorted(nft.table(GUARD)["chains"]) == ["forward", "input", "postrouting"]


# ── host_accepted, текст таблицы ──────────────────────────────────────────────
def test_the_accepted_spec_comes_back_as_put_with_names_and_their_addresses(core_system, core_as, nft):
    spec = replace(SPEC, ssh_notes=(HostNote("dyn.example.org", ("203.0.113.9/32",)),),
                   ssh_allow4=("203.0.113.7/32", "203.0.113.9/32"), tunnel_ssh4=("10.8.1.7",),
                   tunnel_ssh_ports=(2222, 22))
    assert core_as("cli").call("fw.host_accepted") is None
    core_as("agent").call("fw.host_put", spec=spec)
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.host_accepted") == spec


def test_the_accepted_spec_survives_a_restart(core_system, core_env, core_as, accepted):
    lazy, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.host_accepted") == SPEC
        assert agent.call("fw.host_put", spec=SPEC) == HostPut(False), "после перезапуска та же — другая"
    finally:
        lazy.close()


def test_an_image_that_cannot_be_read_is_failed_read_not_none(core_system, core_env, core_as, accepted):
    """«Образ есть, а не прочитан» — не «принятой нет»: иначе шаг S8 решил бы, что правила входа
    из туннеля нет, а агент ставил бы таблицу как впервые."""
    images = [p for p in core_system.tree(CORE_STATE) if "fw.host" in p]
    assert images, f"образа fw.host в каталоге состояния нет: {sorted(core_system.tree(CORE_STATE))}"
    for p in images:
        core_system.unreadable(p)
    lazy, agent = _make.restarted(core_env)
    try:
        outcome.assert_refusal(agent.refused("fw.host_accepted"), "failed", "read")
    finally:
        lazy.close()


def test_the_rendered_text_is_the_table_put_places(core_system, core_as, nft):
    text = table.render(SPEC)
    core_as("agent").call("fw.host_put", spec=SPEC)
    shown = S.run({"tables": {}, "handle": 1}, text)["tables"][GUARD]
    placed = nft.table(GUARD)
    for kind in ("sets", "chains"):
        assert shown[kind] == placed[kind], f"предпросмотр разошёлся с поставленной таблицей ({kind})"


def test_an_image_with_a_field_this_code_does_not_know_is_read(core_system, core_env, core_as, accepted):
    """Образ записал код другого выпуска (откат между 5.x, снятое поле): лишнее поле спецификации пропускается,
    принятая читается."""
    images = []
    for p, raw in core_system.tree(CORE_STATE).items():
        if "fw.host" not in p:
            continue
        doc = json.loads(raw)
        if isinstance(doc.get("body"), dict) and isinstance(doc["body"].get("spec"), dict):
            doc["body"]["spec"]["later_field"] = 1
            core_system.file(p, json.dumps(doc))
            images.append(p)
    assert images, f"образа fw.host со спецификацией нет: {sorted(core_system.tree(CORE_STATE))}"
    lazy, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.host_accepted") == SPEC
    finally:
        lazy.close()


@pytest.mark.parametrize("open_", [False, True], ids=["list", "open-to-all"])
def test_ipv6_to_the_ssh_port_is_closed_even_when_open_to_all(core_system, core_as, nft, open_):
    """IPv6 к SSH не пускается никто: набора IPv6 списка входа нет; «открыто всем» — только IPv4; порт SSH снаружи
    кончается правилом `drop` без семейства (IPv6 туда и падает)."""
    import dataclasses
    assert "ssh_allow6" not in {f.name for f in dataclasses.fields(SPEC)}, "поле IPv6 списка входа живо"
    text = table.render(replace(SPEC, ssh_open=open_))
    lines = [ln.strip() for ln in text.splitlines()]
    p = SPEC.ssh_port
    assert f"tcp dport {p} drop" in lines, "порт SSH снаружи не закрыт для прочих (и IPv6)"
    assert f"tcp dport {p} accept" not in lines, "порт SSH открыт без семейства — по IPv6 тоже"
    assert not [ln for ln in lines if "ip6 saddr" in ln and f"dport {p}" in ln], "IPv6 пускается к порту SSH"
    if open_:
        assert f"meta nfproto ipv4 tcp dport {p} accept" in lines
    else:
        assert "ssh_allow6" not in text

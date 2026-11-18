"""Таблица файервола хоста `inet awg_bot_guard`: принятая постановка (`host_put`), проба
(`host_try`, `host_try_end`), чтения (`host_state`, `host_set`, `host_counters`,
`host_accepted`, `host_relay`) и предпросмотр (`host_render`).

Цена ошибки — запертый сервер или фильтр, который тихо не стоит: текст, ушедший в ядро без
проверки, — ядро отвергает его посреди транзакции и сервер остаётся без таблицы; пробная
таблица в файле загрузки — непроверенный фильтр переживает перезагрузку и запирает вход,
который проба должна была только примерить; проба, которую можно продлить, не кончается;
отказ ядра, после которого файл загрузки уже новый, — после перезагрузки встаёт таблица,
которую ядро не приняло; та же таблица, переставленная на каждом такте агента, рвёт
счётчики и журнал.
"""
from __future__ import annotations

import ipaddress
from dataclasses import replace

import pytest

from awgbot.core.fw.model import TRY_MAX, TRY_MIN, Counted, HostNote, HostPut, HostState, Relay, SetLive

from tests5.core.fw import _make
from tests5.core.fw import _nftscript as S
from tests5.core.fw._make import GUARD, NFT_CONF, OTHER, SPEC, TRY, TRY2
from tests5.kit.core import outcome
from tests5.kit.core.system import CORE_STATE


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


@pytest.fixture()
def accepted(core_system, core_as, nft):
    """Принятая таблица SPEC стоит."""
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True, False)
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
    assert got == HostPut(True, False), got
    [placed] = _make.placed(nft)
    assert placed in _make.checked(nft), "в ядро ушёл текст, которого nft -c не проверял"
    assert nft.loads()[0]["check"] is True, "первым шёл не nft -c"
    assert _allow4(nft) == ["203.0.113.7/32"]
    load = _make.load_file(core_system, placed)
    assert load is not None, "файла загрузки с поставленным текстом под /etc нет"
    assert core_system.mode(load) == 0o644, "файл загрузки читает служба nftables"


def test_every_placement_pins_the_load_at_boot(core_system, core_as, nft):
    """Загрузка при старте системы: служба nftables включена, а её главный конфиг подключает
    файл таблицы — один раз, при каждой постановке, не трогая чужих строк конфига."""
    core_system.file(NFT_CONF, "#!/usr/sbin/nft -f\nflush ruleset\ntable inet mine {\n}\n")
    agent = core_as("agent")
    agent.call("fw.host_put", spec=SPEC)
    agent.call("fw.host_put", spec=OTHER)
    enables = [c.args for c in core_system.calls("systemctl") if "enable" in c.args]
    assert len(enables) >= 2 and all("nftables" in " ".join(a) for a in enables), enables
    conf = core_system.read(NFT_CONF).decode()
    assert "table inet mine {" in conf, "чужие строки главного конфига потеряны"
    load = _make.load_file(core_system, _make.placed(nft)[-1])
    included = [ln for ln in conf.splitlines() if ln.startswith("include")]
    assert len(included) == 1, f"подключение файла не ровно одно: {included}"
    folder = load.rsplit("/", 1)[0]
    assert folder in included[0] or load in included[0], (included, load)


def test_the_same_table_touches_nothing(core_system, core_as, accepted):
    before, files = accepted.changes(), core_system.tree("/etc")
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(False, False)
    assert accepted.changes() == before and core_system.tree("/etc") == files


@pytest.mark.parametrize("lost", ["kernel", "file"])
def test_the_same_table_lost_from_the_kernel_or_the_file_is_placed_again(core_system, core_as, accepted, lost):
    placed = _make.placed(accepted)[-1]
    if lost == "kernel":
        accepted.reboot()
    else:
        core_system.remove(_make.load_file(core_system, placed))
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True, False)
    assert _allow4(accepted) == ["203.0.113.7/32"]
    assert _make.load_file(core_system, placed) is not None


def test_another_table_replaces_the_kernel_and_the_file(core_system, core_as, accepted):
    assert core_as("agent").call("fw.host_put", spec=OTHER) == HostPut(True, False)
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
    assert core_as("agent").call("fw.host_put", spec=OTHER) == HostPut(True, False), "следующая попытка не прошла"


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
       ("ssh_allow6", ("10.0.0.0/8",)), ("ssh_allow6", ("fe80::1%eth0/128",)), ("tunnel_nets4", ("10.8.1.0/24; drop",)),
       ("tunnel_admin4", ("10.8.1.2/32",)), ("admin_dns4", "10.8.1.300"), ("guest_phase", "serving\n"),
       ("ssh_notes", (HostNote("dyn.example.org\n# x", ("203.0.113.9/32",)),))]


@pytest.mark.parametrize("field, value", BAD, ids=[f"{f}-{i}" for i, (f, _v) in enumerate(BAD)])
def test_a_spec_out_of_shape_is_invalid_before_the_host(core_system, core_as, nft, field, value):
    """Строка не по форме стала бы в тексте таблицы правилом nft от root."""
    spec = replace(SPEC, **{field: value})
    err = core_as("agent").refused("fw.host_put", spec=spec)
    assert err.name == "invalid", err
    assert nft.loads() == [] and nft.commands() == [], "спецификация не по форме дошла до nft"
    outcome.check_refusal(core_as("agent").refused("fw.host_render", spec=spec))


def test_without_nft_the_put_is_unavailable(core_system, core_as):
    core_system.program("systemctl", out="")
    err = core_as("agent").refused("fw.host_put", spec=SPEC)
    outcome.assert_refusal(err, "unavailable", "program", program="nft")


# ── host_try / host_try_end ──────────────────────────────────────────────────
def test_a_trial_without_an_accepted_table_is_invalid(core_system, core_as, nft):
    err = core_as("agent").refused("fw.host_try", spec=TRY, seconds=60)
    assert err.name == "invalid", err
    assert nft.changes() == 0


@pytest.mark.parametrize("seconds, why", [(TRY_MIN - 1, "below_min"), (TRY_MAX + 1, "above_max")])
def test_a_term_out_of_range_is_invalid(core_system, core_as, accepted, seconds, why):
    outcome.assert_refusal(core_as("agent").refused("fw.host_try", spec=TRY, seconds=seconds), "invalid", why)


def test_a_trial_goes_only_to_the_kernel_for_its_term(core_system, core_as, accepted):
    files = core_system.tree("/etc")
    agent = core_as("agent")
    assert agent.call("fw.host_try", spec=TRY, seconds=600) is None
    assert _allow4(accepted) == ["198.51.100.9/32"], "в ядре не пробная таблица"
    assert core_system.tree("/etc") == files, "проба тронула файл загрузки"
    state = agent.call("fw.host_state")
    assert 0 < state.try_left <= 600 and state.try_over is False, state
    assert state.in_file is True and state.accepted is True, "файл загрузки — по-прежнему принятая"
    assert agent.call("fw.host_accepted") == SPEC, "проба стала принятой"


def test_a_second_trial_changes_the_table_but_never_extends_the_term(core_system, core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=TRY_MIN)
    agent.call("fw.host_try", spec=TRY2, seconds=TRY_MAX)
    assert _allow4(accepted) == ["198.51.100.10/32"]
    assert 0 < agent.call("fw.host_state").try_left <= TRY_MIN, "вторая проба продлила срок"


def test_try_end_returns_the_accepted_table_and_a_second_one_says_there_was_none(core_system, core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=600)
    assert agent.call("fw.host_try_end") is True
    assert _allow4(accepted) == ["203.0.113.7/32"]
    assert agent.call("fw.host_state").try_left == 0
    assert agent.call("fw.host_try_end") is False, "пробы не было, а ответ — была"


def test_the_same_accepted_table_inside_the_window_keeps_the_trial(core_system, core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=600)
    assert agent.call("fw.host_put", spec=SPEC) == HostPut(False, False)
    assert _allow4(accepted) == ["198.51.100.9/32"], "та же принятая сняла пробу"
    assert agent.call("fw.host_state").try_left > 0


def test_another_accepted_table_during_a_trial_ends_it_and_says_so(core_system, core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=600)
    assert agent.call("fw.host_put", spec=OTHER) == HostPut(True, True)
    assert agent.call("fw.host_state").try_left == 0
    assert _allow4(accepted) == ["203.0.113.7/32"] and sorted(accepted.set_elems(GUARD, "tunnel_admin4")) == \
        ["10.8.1.2", "10.8.1.3"]


def test_a_failed_accepted_put_during_a_trial_keeps_the_trial(core_system, core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=600)
    accepted.fail("check")
    assert agent.refused("fw.host_put", spec=OTHER).name == "failed"
    accepted.heal()
    assert agent.call("fw.host_state").try_left > 0 and _allow4(accepted) == ["198.51.100.9/32"]


@pytest.mark.parametrize("when", ["check", "load"])
def test_a_refused_trial_is_failed_and_leaves_no_trial(core_system, core_as, accepted, when):
    agent = core_as("agent")
    accepted.fail(when, match="198.51.100.9")
    assert agent.refused("fw.host_try", spec=TRY, seconds=600).name == "failed"
    accepted.heal()
    assert agent.call("fw.host_state").try_left == 0
    assert _allow4(accepted) == ["203.0.113.7/32"]
    assert agent.call("fw.host_try_end") is False


def test_a_trial_cut_by_a_restart_is_not_running_after_it_and_ends_with_the_accepted(core_system, core_env,
                                                                                     core_as, accepted):
    """Перезапуск службы хоста посреди пробы: пробы после него нет (её срок не переживает
    процесс), а `host_try_end` в любом случае оставляет в ядре принятую."""
    core_as("agent").call("fw.host_try", spec=TRY, seconds=600)
    lazy, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.host_state").try_left == 0
        agent.call("fw.host_try_end")
        assert _allow4(accepted) == ["203.0.113.7/32"], "после перезапуска в ядре осталась проба"
        assert agent.call("fw.host_state").try_over is False
    finally:
        lazy.close()


# ── host_state ───────────────────────────────────────────────────────────────
def test_the_state_before_any_put_is_all_absent(core_system, core_as, nft):
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.host_state") == HostState(False, False, False, False, 0, False)


def test_the_state_after_a_put_reports_table_file_and_masquerade(core_system, core_as, accepted):
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.host_state") == HostState(True, True, True, True, 0, False)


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


# ── host_set / host_counters / host_relay ────────────────────────────────────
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


def test_counters_of_a_dynamic_set_come_with_their_packets(core_system, core_as, nft):
    nft.load("table inet awg_bot_guard {\n set tg_seen4 {\n type ipv4_addr\n flags dynamic,timeout\n timeout 10m\n"
             " }\n}\n")
    nft.count(GUARD, "tg_seen4", "192.0.2.10", 7)
    nft.count(GUARD, "tg_seen4", "192.0.2.11", 0)
    got = core_as("cli").call("fw.host_counters", name="tg_seen4")
    assert sorted(got, key=lambda c: c.addr) == [Counted("192.0.2.10", 7), Counted("192.0.2.11", 0)], got


def test_the_relay_rule_and_its_packets(core_system, core_as, nft):
    spec = replace(SPEC, guest_phase="relay", relay_host4="198.51.100.77", relay_port=51830, relay_udp_port=51830,
                   relay_udp_ports=(51830,))
    agent = core_as("agent")
    assert agent.call("fw.host_relay") == Relay(False, 0), "таблицы нет — правила нет"
    agent.call("fw.host_put", spec=spec)
    # правило пересылки — с действием `dnat … to`; `ct status dnat` пересылки — не оно
    chain = next(n for n, c in nft.table(GUARD)["chains"].items() if any("dnat ip to" in r for r in c["rules"]))
    nft.set_rule_counter(GUARD, chain, "dnat ip to", 42)
    assert agent.call("fw.host_relay") == Relay(True, 42)
    agent.call("fw.host_put", spec=SPEC)
    assert agent.call("fw.host_relay").present is False, "пересылки нет в спецификации, а правило стоит"


# ── host_accepted / host_render ──────────────────────────────────────────────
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
        assert agent.call("fw.host_put", spec=SPEC) == HostPut(False, False), "после перезапуска та же — другая"
    finally:
        lazy.close()


def test_an_image_that_cannot_be_read_is_failed_read_not_none(core_system, core_env, core_as, accepted):
    """«Образ есть, а не прочитан» — не «принятой нет»: иначе шаг S8 решил бы, что правила входа
    из туннеля нет, а агент ставил бы таблицу как впервые."""
    images = [p for p in core_system.tree(CORE_STATE) if "fw.host" in p and "trial" not in p]
    assert images, f"образа fw.host в каталоге состояния нет: {sorted(core_system.tree(CORE_STATE))}"
    for p in images:
        core_system.unreadable(p)
    lazy, agent = _make.restarted(core_env)
    try:
        outcome.assert_refusal(agent.refused("fw.host_accepted"), "failed", "read")
    finally:
        lazy.close()


def test_render_is_the_table_put_would_place_and_touches_nothing(core_system, core_as, nft):
    files = core_system.tree("/")
    text = core_as("agent").call("fw.host_render", spec=SPEC)
    assert core_system.tree("/") == files and nft.loads() == [] and nft.commands() == []
    core_as("agent").call("fw.host_put", spec=SPEC)
    shown = S.run({"tables": {}, "handle": 1}, text)["tables"][GUARD]
    placed = nft.table(GUARD)
    for kind in ("sets", "chains"):
        assert shown[kind] == placed[kind], f"предпросмотр разошёлся с поставленной таблицей ({kind})"


def test_render_of_a_text_above_the_limit_is_limit_text(core_system, core_as, nft):
    many4 = tuple(f"10.{i // 256}.{i % 256}.1/32" for i in range(4096))
    many6 = tuple(f"2001:db8:{i + 1:x}::/48" for i in range(4096))     # запись канонична: «2001:db8:0::» — не по форме
    nets = tuple(f"10.{100 + i // 256}.{i % 256}.0/24" for i in range(4096))
    notes = tuple(HostNote(f"n{i}.example.org", tuple(f"10.{200 + i // 64}.{i % 64}.{j}/32" for j in range(64)))
                  for i in range(256))
    admins = tuple(f"10.{100 + i // 256}.{i % 256}.2" for i in range(4096))
    spec = replace(SPEC, ssh_allow4=many4, ssh_allow6=many6, tunnel_nets4=nets, ssh_notes=notes, tunnel_admin4=admins)
    err = core_as("agent").refused("fw.host_render", spec=spec)
    outcome.assert_refusal(err, "limit", "text")

"""`link`: линк слота до шлюза на сервере — `slot_put`, `slot_join`, `slot_rekey`, `slot_reset`,
`slot_rollback`, `slot_side`, `slot_ping`.

Исход исполнителя — `Ran` (отказ скрипта — `refused` с кодом строки причины, срок — `timeout`);
отказ операции — только когда прогон не начат: идёт прогон по тому же линку дольше 5 с —
`busy{lock}`, каталога скриптов нет — `unavailable{scripts}`, значение не по форме — `invalid`.

Цена ошибки: отказ скрипта, принятый за успех, — агент считает слот на новых ключах, шлюз
отрезан; два прогона по одному линку разом — конфиг сторон перемешан; ключ в аргументах или
в тексте исхода — закрытый ключ линка в журнале процесса и агента; окружение службы хоста,
унаследованное скриптом, — переменные процесса меняют поведение скрипта.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.proto.types import SYS_TEXT_MAX
from awgbot.core.link.model import SCRIPT_S

from tests5.core.iface import _make as kernel
from tests5.core.link import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import alive


@pytest.fixture()
def scripts(core_system):
    mk.install(core_system)
    return core_system


# ── исходы ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("step", ["reassert", "adopt"])
def test_slot_put_without_a_summary_line_is_done_by_the_exit_code(scripts, core_as, step):
    mk.answer(scripts, mk.SLOT, out="линк поднят\n")
    outcome.assert_ran(core_as("agent").call("link.slot_put", link=mk.slot(), step=step), "ok", how="done")
    assert len(scripts.calls(mk.SLOT)) == 1


@pytest.mark.parametrize("step, word", [("stage", "staged"), ("revert", "reverted"), ("revert", "nothing"),
                                        ("drop", "dropped")])
def test_slot_join_answers_the_word_of_its_summary_line(scripts, core_as, step, word):
    mk.answer(scripts, mk.SLOT, out=f"шаг\njoin: {word}\n")
    kw = {"join": mk.JOIN} if step == "stage" else {}
    outcome.assert_ran(core_as("agent").call("link.slot_join", link=mk.slot(), step=step, **kw), "ok", how=word)


@pytest.mark.parametrize("step, word", [("stage", "staged"), ("commit", "committed"), ("revert", "reverted"),
                                        ("drop", "dropped")])
def test_slot_rekey_answers_the_word_of_its_summary_line(scripts, core_as, step, word):
    mk.answer(scripts, mk.SLOT, out=f"rekey: {word}\n")
    outcome.assert_ran(core_as("agent").call("link.slot_rekey", link=mk.slot(), step=step), "ok", how=word)


@pytest.mark.parametrize("op", ["link.slot_reset", "link.slot_rollback"])
def test_reset_and_rollback_are_done(scripts, core_as, op):
    mk.answer(scripts, mk.SLOT)
    outcome.assert_ran(core_as("agent").call(op, link=mk.slot()), "ok", how="done")


@pytest.mark.parametrize("why", ["arg_missing", "port_taken", "no_endpoint", "awg_gen1", "tool_missing",
                                 "link_down_prev"])
def test_a_refusal_of_the_join_script_is_an_outcome_with_its_code(scripts, core_as, why):
    mk.answer(scripts, mk.SLOT, err=f"ОШИБКА[{why}]: слова для человека\n", code=1)
    ran = core_as("agent").call("link.slot_join", link=mk.slot(), step="stage", join=mk.JOIN)
    outcome.assert_ran(ran, "refused", why=why)
    assert "слова для человека" in ran.text


@pytest.mark.parametrize("why", ["no_conf", "conf_incomplete", "no_next", "link_down_reverted"])
def test_a_refusal_of_the_rekey_script_is_an_outcome_with_its_code(scripts, core_as, why):
    mk.answer(scripts, mk.SLOT, err=f"  ОШИБКА[{why}]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.slot_rekey", link=mk.slot(), step="commit"), "refused", why=why)


def test_a_refusal_without_a_listed_code_is_unknown(scripts, core_as):
    mk.answer(scripts, mk.SLOT, err="ОШИБКА: строка без кода\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.slot_rollback", link=mk.slot()), "refused", why="unknown")


def test_a_script_that_outlives_its_term_is_a_timeout_outcome_and_is_killed(scripts, core_as, core_scaled):
    core_scaled(SCRIPT_S)
    mk.answer(scripts, mk.SLOT, hang=True, ignore_term=True)
    outcome.assert_ran(core_as("agent").call("link.slot_put", link=mk.slot(), step="reassert"), "timeout")
    [call] = scripts.calls(mk.SLOT)
    assert not alive(call.pid)


def test_a_long_output_is_cut_to_the_text_limit(scripts, core_as):
    mk.answer(scripts, mk.SLOT, err="x" * (SYS_TEXT_MAX * 3) + "\nОШИБКА[no_conf]: нет\n", code=1)
    ran = core_as("agent").call("link.slot_rekey", link=mk.slot(), step="commit")
    outcome.assert_ran(ran, "refused", why="no_conf")
    assert len(ran.text) <= SYS_TEXT_MAX


# ── вход до запуска ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("step, kw, why", [("stage", {}, None), ("revert", {"join": mk.JOIN}, "extra"),
                                           ("drop", {"replace": True}, "extra"),
                                           ("stage", {"join": "0123456789ABCDEZ"}, None)])
def test_slot_join_arguments_out_of_their_step_are_invalid_before_the_script(scripts, core_as, step, kw, why):
    err = core_as("agent").refused("link.slot_join", link=mk.slot(), step=step, **kw)
    assert err.name == "invalid", err
    if why:
        assert err.data.get("why") == why, err
    assert scripts.calls(mk.SLOT) == []


@pytest.mark.parametrize("step", ["commit", "revert", "drop"])
def test_i1_outside_the_stage_is_invalid_extra(scripts, core_as, step):
    err = core_as("agent").refused("link.slot_rekey", link=mk.slot(), step=step, i1="<b 0xc0ffee>")
    outcome.assert_refusal(err, "invalid", "extra")
    assert scripts.calls(mk.SLOT) == []


@pytest.mark.parametrize("field, value", [("net", "198.51.100.0/31"), ("endpoint_host", "-oProxy"),
                                          ("endpoint_host", "a b"), ("keepalive", "25;rm"), ("iface", "eth0;x")])
def test_a_value_out_of_shape_is_invalid_before_the_lock_and_the_script(scripts, core_as, field, value):
    import dataclasses
    link = dataclasses.replace(mk.slot(), **{field: value})
    err = core_as("agent").refused("link.slot_put", link=link, step="reassert")
    assert err.name == "invalid", err
    assert scripts.calls(mk.SLOT) == []


@pytest.mark.parametrize("op, kw", [("link.slot_put", {"step": "reassert"}),
                                    ("link.slot_join", {"step": "stage", "join": mk.JOIN}),
                                    ("link.slot_rekey", {"step": "stage"}), ("link.slot_reset", {}),
                                    ("link.slot_rollback", {})])
def test_an_action_on_a_link_not_of_a_slot_is_invalid_and_runs_nothing(scripts, core_as, op, kw):
    """Действия, как и чтения, — только по линкам слотов: `--rollback` по чужому имени стёр бы его конфиг."""
    import dataclasses
    err = core_as("agent").refused(op, link=dataclasses.replace(mk.slot(), iface="awg0"), **kw)
    assert (err.name, err.data.get("path"), err.data.get("why")) == ("invalid", "iface", "link"), err
    assert scripts.calls(mk.SLOT) == []


def test_without_the_scripts_directory_the_operation_is_unavailable(core_system, core_as):
    core_system.remove("/opt/awg-bot/install")
    err = core_as("agent").refused("link.slot_put", link=mk.slot(), step="reassert")
    outcome.assert_refusal(err, "unavailable", "scripts")
    assert core_system.calls() == []


# ── окружение и ключи ────────────────────────────────────────────────────────
def test_the_script_gets_no_environment_of_the_process(scripts, core_as, monkeypatch):
    monkeypatch.setenv("AWG_LEAK_PROBE", "DUMMY_LEAK")
    mk.answer(scripts, mk.SLOT)
    core_as("agent").call("link.slot_put", link=mk.slot(), step="reassert")
    [call] = scripts.calls(mk.SLOT)
    assert "AWG_LEAK_PROBE" not in call.env, "окружение службы хоста досталось скрипту"
    assert "203.0.113.1" in mk.env_values(call) and "51001" in mk.env_values(call), \
        "значения линка не дошли до скрипта окружением"


def test_the_i1_of_the_stage_goes_by_the_environment(scripts, core_as):
    mk.answer(scripts, mk.SLOT, out="rekey: staged\n")
    core_as("agent").call("link.slot_rekey", link=mk.slot(), step="stage", i1="<b 0xc0ffee>")
    [call] = scripts.calls(mk.SLOT)
    assert "<b 0xc0ffee>" in mk.env_values(call) and "<b 0xc0ffee>" not in " ".join(call.argv)


def test_a_key_printed_by_the_script_does_not_leave_the_host_service(scripts, core_as):
    mk.answer(scripts, mk.SLOT, out=f"PrivateKey = {mk.PRIV}\njoin: staged\n", err=f"psk {mk.PSK}\n")
    ran = core_as("agent").call("link.slot_join", link=mk.slot(), step="stage", join=mk.JOIN)
    outcome.assert_ran(ran, "ok", how="staged")
    mk.secrets_absent(ran)


# ── замок на линк ────────────────────────────────────────────────────────────
def test_a_second_run_on_the_same_link_is_busy_lock_and_runs_nothing(scripts, core_as, core_dispatcher, core_scaled):
    core_scaled(SCRIPT_S)
    mk.answer(scripts, mk.SLOT, gate="slot1")
    first = core_as("agent")
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", first.call("link.slot_put", link=mk.slot(),
                                                                         step="reassert")))
    t.start()
    try:
        scripts.wait_started(mk.SLOT)
        err = CoreCaller(core_dispatcher, "agent").refused("link.slot_rekey", link=mk.slot(), step="commit")
        outcome.assert_refusal(err, "busy", "lock")
        assert len(scripts.calls(mk.SLOT)) == 1, "второй прогон по тому же линку запущен"
    finally:
        scripts.open_gate("slot1")
        t.join(60)
    outcome.assert_ran(box["ran"], "ok", how="done")


def test_runs_on_different_links_go_side_by_side(scripts, core_as, core_dispatcher):
    mk.answer(scripts, mk.SLOT, gate="slot1", has=["awglink1"])
    first = core_as("agent")
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", first.call("link.slot_put", link=mk.slot("awglink1"),
                                                                         step="reassert")))
    t.start()
    try:
        scripts.wait_started(mk.SLOT)
        other = CoreCaller(core_dispatcher, "agent")
        outcome.assert_ran(other.call("link.slot_put", link=mk.slot("awglink2"), step="reassert"), "ok", how="done")
    finally:
        scripts.open_gate("slot1")
        t.join(60)



# ── slot_side ────────────────────────────────────────────────────────────────
def test_slot_side_gives_the_gateway_side_lines_with_its_key(scripts, core_as):
    scripts.file("/root/gw-awglink1.conf", f"[Interface]\nPrivateKey = {mk.PRIV}\nAddress = 198.51.100.2/30\n"
                                           f"\n[Peer]\nPublicKey = {mk.PEER_PUB}\nEndpoint = 203.0.113.1:51001\n"
                                           "AllowedIPs = 198.51.100.1/32\n", 0o600)
    got = core_as("agent").call("link.slot_side", iface="awglink1")
    assert got.kind == "link"
    assert ("Interface", "PrivateKey", mk.PRIV) in {(ln.section, ln.key, ln.value) for ln in got.lines}


def test_slot_side_without_the_file_is_invalid_unknown(scripts, core_as):
    outcome.assert_refusal(core_as("agent").refused("link.slot_side", iface="awglink1"), "invalid", "unknown")
    outcome.assert_refusal(core_as("agent").refused("link.slot_side", iface="awglink1", stage="next"),
                           "invalid", "unknown")


def test_slot_side_with_a_line_outside_the_allow_list_is_failed_read(scripts, core_as):
    scripts.file("/root/gw-awglink1.conf", f"[Interface]\nPrivateKey = {mk.PRIV}\nPostUp = touch /x\n", 0o600)
    err = core_as("agent").refused("link.slot_side", iface="awglink1")
    outcome.assert_refusal(err, "failed", "read")
    mk.secrets_absent(err.data)


def test_slot_side_unreadable_is_failed_read(scripts, core_as):
    scripts.unreadable("/root/gw-awglink1.conf")
    outcome.assert_refusal(core_as("agent").refused("link.slot_side", iface="awglink1"), "failed", "read")


# ── slot_ping ────────────────────────────────────────────────────────────────
def _ping_world(system, times):
    k = kernel.Kernel(system)
    k.up("awglink1", addrs=["198.51.100.1/30"])
    lines = "".join(f"64 bytes from 198.51.100.2: icmp_seq={i + 1} ttl=64 time={t} ms\n" for i, t in enumerate(times))
    system.program("ping", out="PING 198.51.100.2\n" + lines, code=0 if times else 1)
    return k


def test_slot_ping_answers_the_median_of_the_replies_from_the_other_side(core_system, core_as):
    _ping_world(core_system, ["10.0", "30.0", "20.0"])
    assert core_as("agent").call("link.slot_ping", iface="awglink1").ms == 20
    [call] = core_system.calls("ping")
    assert "198.51.100.2" in call.args, "пинг ушёл не на вторую сторону /30"


def test_slot_ping_without_replies_is_none(core_system, core_as):
    _ping_world(core_system, [])
    assert core_as("agent").call("link.slot_ping", iface="awglink1").ms is None


def test_slot_ping_of_a_missing_link_is_none(core_system, core_as):
    kernel.Kernel(core_system)
    core_system.program("ping", code=2)
    assert core_as("agent").call("link.slot_ping", iface="awglink1").ms is None


def test_slot_ping_of_a_link_not_slash_30_is_none(core_system, core_as):
    k = kernel.Kernel(core_system)
    k.up("awglink1", addrs=["198.51.100.1/24"])
    core_system.program("ping", out="time=5.0 ms\n")
    assert core_as("agent").call("link.slot_ping", iface="awglink1").ms is None


@pytest.mark.parametrize("iface", ["awg0", "awgpair0", "eth0"])
def test_slot_ping_of_a_name_not_of_a_slot_link_is_invalid(core_system, core_as, iface):
    kernel.Kernel(core_system)
    assert core_as("agent").refused("link.slot_ping", iface=iface).name == "invalid"
    assert core_system.calls("ping") == []


def test_the_users_subnet_and_the_conf_dir_go_by_the_environment(scripts, core_as):
    import dataclasses
    mk.answer(scripts, mk.SLOT, out="rekey: staged\n")
    core_as("agent").call("link.slot_rekey", link=dataclasses.replace(mk.slot(), client_subnet="10.8.1.0/24"),
                          step="stage", i1="<b 0xc0ffee>")
    [call] = scripts.calls(mk.SLOT)
    env = dict(call.env)
    assert env.get("CLIENT_SUBNET") == "10.8.1.0/24", env
    assert str(env.get("AWG_CONF_DIR", "")).startswith("/"), env


def test_a_users_subnet_with_host_bits_is_invalid_before_the_script(scripts, core_as):
    import dataclasses
    link = dataclasses.replace(mk.slot(), client_subnet="10.8.1.1/24")
    assert core_as("agent").refused("link.slot_put", link=link, step="reassert").name == "invalid"
    assert scripts.calls(mk.SLOT) == []

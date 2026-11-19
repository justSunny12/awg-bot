"""Скриптовые действия зоны: `shell`, `store_mount`, `serve`, `relay`, `relay_flush`, `teardown`,
`wipe`, `guest_mem` — исход `Ran` с кодами строк скрипта зоны (§14.5 договора области).

Цена ошибки: отказ скрипта, отданный отказом операции, — агент принимает «nft отверг таблицу»
за сбой связи и повторяет переезд, не говоря администратору причины; предупреждение, потерянное
в журнале службы хоста, — устройства клона выходят маскарадом, а карточка резерва этого не
показывает; скрипт, снятый по сроку и оставленный жить, — второй прогон зоны поверх первого;
адрес пересылки хвоста не по форме, дошедший до скрипта, — DNAT хвоста основе на чужой адрес.
"""
from __future__ import annotations

import pytest

from tests5.core.zone import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import alive


@pytest.fixture()
def zone(core_system):
    mk.install(core_system)
    return core_system


ARGS = {
    "shell": dict(nets=mk.NETS, channel_port=40001),
    "serve": dict(nets=mk.NETS, webhook_port=8443),
    "relay": dict(nets=mk.NETS, to="203.0.113.9:51820"),
    "relay_flush": dict(nets=mk.NETS),
    "teardown": dict(nets=mk.NETS),
    "wipe": dict(nets=mk.NETS),
    "guest_mem": dict(nets=mk.NETS, memory_mb=512),
}
REFUSALS = {
    "shell": ("netns", "veth", "nft_rejected", "state_write", "tool_missing"),
    "serve": ("no_clone", "nft_rejected"),
    "relay": ("no_clone", "clone_read", "clone_rejected", "nft_rejected"),
    "guest_mem": ("no_unit", "mem_write"),
}
WARNS = {
    "shell": ("tg_veth", "side_kept", "side_create", "side_rejected", "low_ports"),
    "relay": ("no_conntrack",),
    "relay_flush": ("no_conntrack",),
}
SCRIPT_TIMED = ("shell", "serve", "relay", "teardown", "wipe")


@pytest.mark.parametrize("op", sorted(ARGS))
def test_a_successful_run_is_ok_done(zone, core_as, op):
    mk.answer(zone, out=mk.OK_LINE[op] + "\n")
    got = core_as("agent").call(f"zone.{op}", **ARGS[op])
    outcome.assert_ran(got, "ok", how="done", warns=())
    assert len(mk.script_calls(zone)) == 1, "действие зоны — один прогон скрипта"


@pytest.mark.parametrize("op, why", [(op, why) for op, codes in REFUSALS.items() for why in codes])
def test_a_refusal_of_the_script_is_a_ran_with_its_code(zone, core_as, op, why):
    mk.answer(zone, err=f"ОШИБКА[{why}]: DUMMY слова\n", code=1)
    got = core_as("agent").call(f"zone.{op}", **ARGS[op])
    outcome.assert_ran(got, "refused", why=why)


@pytest.mark.parametrize("op, warn", [(op, w) for op, ws in WARNS.items() for w in ws])
def test_a_warning_of_a_successful_run_reaches_the_agent_as_a_code(zone, core_as, op, warn):
    mk.answer(zone, out=mk.OK_LINE[op] + "\n", err=f"ВНИМАНИЕ[{warn}]: DUMMY слова\n")
    got = core_as("agent").call(f"zone.{op}", **ARGS[op])
    outcome.assert_ran(got, "ok", how="done", warns=(warn,))


def test_several_warnings_keep_their_order(zone, core_as):
    mk.answer(zone, out="shell: ok\n", err="ВНИМАНИЕ[side_kept]: a\nВНИМАНИЕ[low_ports]: b\n")
    got = core_as("agent").call("zone.shell", **ARGS["shell"])
    outcome.assert_ran(got, "ok", how="done", warns=("side_kept", "low_ports"))


@pytest.mark.parametrize("err", ["ОШИБКА[zzz_not_listed]: слова\n", "ОШИБКА: без кода\n", ""],
                         ids=["code-off-list", "no-code", "silent"])
def test_a_refusal_without_a_known_code_is_unknown_not_invented(zone, core_as, err):
    mk.answer(zone, err=err, code=1)
    outcome.assert_ran(core_as("agent").call("zone.serve", **ARGS["serve"]), "refused", why="unknown")


def test_a_warning_code_off_the_list_does_not_break_the_outcome(zone, core_as):
    mk.answer(zone, out="serve: ok\n", err="ВНИМАНИЕ[zzz_not_listed]: слова\n")
    got = core_as("agent").call("zone.serve", **ARGS["serve"])
    outcome.assert_ran(got, "ok", how="done")


@pytest.mark.parametrize("op", SCRIPT_TIMED)
def test_a_script_that_hangs_is_a_timeout_and_is_killed(zone, core_faster, core_as, op):
    mk.answer(zone, hang=True)
    got = core_as("agent").call(f"zone.{op}", **ARGS[op])
    outcome.assert_ran(got, "timeout")
    [call] = mk.script_calls(zone)
    assert not alive(call.pid), "скрипт зоны, снятый по сроку, остался жить"


def test_a_script_deaf_to_term_is_killed_too(zone, core_faster, core_as):
    mk.answer(zone, hang=True, ignore_term=True)
    outcome.assert_ran(core_as("agent").call("zone.wipe", **ARGS["wipe"]), "timeout")
    assert not alive(mk.script_calls(zone)[0].pid)


def test_without_the_scripts_directory_the_action_is_unavailable(core_system, core_as):
    mk.units(core_system)
    core_system.remove("/opt/awg-bot/install")
    err = core_as("agent").refused("zone.shell", **ARGS["shell"])
    outcome.assert_refusal(err, "unavailable", "scripts")
    assert core_system.calls(mk.SCRIPT) == []


def test_the_nets_reach_the_script_on_every_call(zone, core_as):
    """Подсети и таблица — из настроек агента на каждый вызов: скрипт и агент не расходятся."""
    mk.answer(zone, out="teardown: ok\n")
    core_as("agent").call("zone.teardown", **ARGS["teardown"])
    [call] = mk.script_calls(zone)
    text = " ".join(call.argv) + "\n" + mk.env_text(call)
    for value in ("192.0.2.0/30", "192.0.2.4/30", "192.0.2.8/30", "198.51.100.0/24", "100"):
        assert value in text, f"{value} не дошло до скрипта зоны"


# ── store_mount ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["tmpfs-noswap", "ramfs"])
def test_store_mount_names_the_kind_of_the_store(zone, core_as, kind):
    mk.answer(zone, out=f"store: {kind}\n")
    got = core_as("agent").call("zone.store_mount", nets=mk.NETS, size_mb=64)
    outcome.assert_ran(got, "ok", how=kind)


@pytest.mark.parametrize("why", ["store_mount", "store_umount", "guest_busy"])
def test_store_mount_refusals_are_its_codes(zone, core_as, why):
    """`guest_busy`: гостевой экземпляр работает — хранилище не тронуто."""
    mk.answer(zone, err=f"ОШИБКА[{why}]: DUMMY\n", code=1)
    outcome.assert_ran(core_as("agent").call("zone.store_mount", nets=mk.NETS, size_mb=0), "refused", why=why)


def test_store_mount_resize_is_a_warning(zone, core_as):
    mk.answer(zone, out="store: tmpfs-noswap\n", err="ВНИМАНИЕ[store_resize]: DUMMY\n")
    got = core_as("agent").call("zone.store_mount", nets=mk.NETS, size_mb=128)
    outcome.assert_ran(got, "ok", how="tmpfs-noswap", warns=("store_resize",))


def test_the_opening_process_mounts_the_store_like_the_agent(zone, core_as):
    mk.answer(zone, out="store: ramfs\n")
    outcome.assert_ran(core_as("open").call("zone.store_mount", nets=mk.NETS, size_mb=0), "ok", how="ramfs")


# ── relay ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("to", ["203.0.113.9", "203.0.113.9:0", "203.0.113.9:65536", "203.0.113.9:1\nx",
                                "-x:1", "203.0.113.9:1;reboot", "", "host name:1"])
def test_a_relay_target_out_of_shape_is_invalid_and_runs_nothing(zone, core_as, to):
    err = core_as("agent").refused("zone.relay", nets=mk.NETS, to=to)
    assert err.name == "invalid", err
    outcome.check_refusal(err)
    assert mk.script_calls(zone) == []


# ── guest_mem: потолок памяти не выше памяти хоста без запаса ─────────────────
def _mem_values(call):
    return " ".join(call.argv) + "\n" + mk.env_text(call)


def test_a_ceiling_within_the_host_reaches_the_script_as_asked(zone, core_as):
    mk.meminfo(zone, 4096)
    mk.answer(zone, out=mk.OK_LINE["guest_mem"] + "\n")
    core_as("agent").call("zone.guest_mem", nets=mk.NETS, memory_mb=1000)
    assert "1000" in _mem_values(mk.script_calls(zone)[0])


def test_a_ceiling_above_the_host_is_cut_to_the_host_less_its_keep(zone, core_as):
    """Хост 1 ГиБ, гостю просили 4 ГиБ: службам самого резерва остаётся 256 МБ."""
    from awgbot.core.zone.model import GUEST_HOST_KEEP_MB
    mk.meminfo(zone, 1024)
    mk.answer(zone, out=mk.OK_LINE["guest_mem"] + "\n")
    core_as("agent").call("zone.guest_mem", nets=mk.NETS, memory_mb=4096)
    text = _mem_values(mk.script_calls(zone)[0])
    assert "4096" not in text, "потолок выше памяти хоста дошёл до юнита гостя"
    assert str(1024 - GUEST_HOST_KEEP_MB) in text, text


def test_the_script_writes_the_state_of_the_zone_into_the_directory_of_the_host_service(zone, core_as):
    """Итог скрипта (`state.json`) служба хоста читает от root — каталог ему дан её, а не
    каталог, куда пишет агент или гость."""
    mk.answer(zone, out=mk.OK_LINE["teardown"] + "\n")
    core_as("agent").call("zone.teardown", **ARGS["teardown"])
    [call] = mk.script_calls(zone)
    values = set(call.env.values())
    assert mk.STATE_DIR in values, call.env
    assert not any(v.startswith("/run/awg-bot/") for v in values), call.env

"""`link`: линк шлюза к резерву — `gw_rsv_up`, `gw_rsv_put`, `gw_rsv_reassert`, `gw_rsv_tg`,
`gw_rsv_state`, `gw_rsv_transfer`.

Намеренное изменение: открыть пересылку без источников нельзя — `open` с пустым перечнем —
`invalid{why: empty}` (закрыть — это `close`).

Цена ошибки: пустой `open`, принятый скриптом, — пересылка открыта «для всех» или закрыта
молча, и пользователи при переезде без транзита; источники у `close`, принятые молча, —
вызывающий думает, что пересылка сужена, а она закрыта; счётчики линка, отданные нулём при
отсутствии линка, — пульт рисует «трафика нет» вместо «линка нет».
"""
from __future__ import annotations

import pytest

from tests5.core.iface import _make as kernel
from tests5.core.link import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    return core_system


# ── gw_rsv_up ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("word", ["up", "same"])
def test_up_answers_whether_the_link_was_touched(scripts, core_as, word):
    mk.answer(scripts, mk.RSV, out=f"up: {'ok' if word == 'up' else 'same'}\n")
    ran = core_as("agent").call("link.gw_rsv_up", conf=mk.conf("rsvlink"), admin_ips=("192.0.2.10",))
    outcome.assert_ran(ran, "ok", how=word)
    [call] = scripts.calls(mk.RSV)
    assert "192.0.2.10" in mk.env_values(call) + " ".join(call.argv), "адреса устройств администратора не дошли"
    mk.no_secret_in_args(scripts)


@pytest.mark.parametrize("why", ["conf_rejected", "no_space", "read", "self_install", "link_down", "nft_rejected"])
def test_up_refusals_are_their_codes(scripts, core_as, why):
    mk.answer(scripts, mk.RSV, err=f"ОШИБКА[{why}]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_up", conf=mk.conf("rsvlink"), admin_ips=()), "refused",
                       why=why)


def test_a_conf_of_another_kind_or_outside_the_rsvlink_list_is_invalid_before_any_run(scripts, core_as):
    agent = core_as("agent")
    assert agent.refused("link.gw_rsv_up", conf=mk.conf("link"), admin_ips=()).name == "invalid"
    bad = mk.conf("rsvlink", extra=[("Interface", 0, "PostUp", "touch /x")])
    assert agent.refused("link.gw_rsv_up", conf=bad, admin_ips=()).name == "invalid"
    assert scripts.calls(mk.RSV) == []


# ── gw_rsv_put ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("step, out, word, sources", [
    ("open", "open: 192.0.2.0/24\n", "opened", ("192.0.2.0/24",)),
    ("close", "close: ok\n", "closed", ()),
    ("down", "down: ok\n", "down", ()),
    ("remove", "remove: ok\n", "removed", ())])
def test_each_step_answers_its_word(scripts, core_as, step, out, word, sources):
    mk.answer(scripts, mk.RSV, out=out)
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_put", step=step, sources=sources), "ok", how=word)


def test_open_without_sources_is_invalid_empty_and_runs_nothing(scripts, core_as):
    outcome.assert_refusal(core_as("agent").refused("link.gw_rsv_put", step="open", sources=()), "invalid", "empty")
    assert scripts.calls(mk.RSV) == []


@pytest.mark.parametrize("step", ["close", "down", "remove"])
def test_sources_at_a_step_other_than_open_are_invalid_extra(scripts, core_as, step):
    err = core_as("agent").refused("link.gw_rsv_put", step=step, sources=("192.0.2.0/24",))
    outcome.assert_refusal(err, "invalid", "extra")
    assert scripts.calls(mk.RSV) == []


def test_the_sources_reach_the_script(scripts, core_as):
    mk.answer(scripts, mk.RSV, out="open: 192.0.2.0/24 198.51.100.0/24\n")
    core_as("agent").call("link.gw_rsv_put", step="open", sources=("192.0.2.0/24", "198.51.100.0/24"))
    [call] = scripts.calls(mk.RSV)
    seen = mk.env_values(call) + " ".join(call.argv)
    assert "192.0.2.0/24" in seen and "198.51.100.0/24" in seen


def test_a_refusal_no_sources_is_its_code(scripts, core_as):
    mk.answer(scripts, mk.RSV, err="ОШИБКА[no_sources]: нет подсетей\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_put", step="open", sources=("192.0.2.0/24",)),
                       "refused", why="no_sources")


# ── gw_rsv_reassert, gw_rsv_tg ───────────────────────────────────────────────
@pytest.mark.parametrize("out, word", [("reassert: ok\n", "done"), ("reassert: конфига нет\n", "no_conf")])
def test_reassert_is_done_or_no_conf(scripts, core_as, out, word):
    mk.answer(scripts, mk.RSV, out=out)
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_reassert"), "ok", how=word)


@pytest.mark.parametrize("on, out, word", [
    (False, "tg: off\n", "off"), (True, "tg: on\n", "on"),
    (True, "tg: on — линк к резерву опущен, блок встанет вместе с ним\n", "on_pending_link"),
    (True, "tg: on — юнита агента нет, блок встанет следующим включением\n", "on_pending_unit")])
def test_tg_answers_its_variant(scripts, core_as, on, out, word):
    mk.answer(scripts, mk.RSV, out=out)
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_tg", on=on), "ok", how=word)


def test_tg_with_a_dropped_block_warns(scripts, core_as):
    mk.answer(scripts, mk.RSV, out="tg: on\n", err="ВНИМАНИЕ[tg_block_dropped]: nft не принял таблицу с блоком tg\n")
    outcome.assert_ran(core_as("agent").call("link.gw_rsv_tg", on=True), "ok", how="on", warns=("tg_block_dropped",))


def test_tg_names_the_unit_of_the_bot_part_to_the_script(scripts, core_as):
    """Bot API говорит только бот: метятся сокеты юнита части бота."""
    mk.answer(scripts, mk.RSV, out="tg: on\n")
    core_as("agent").call("link.gw_rsv_tg", on=True)
    [call] = scripts.calls(mk.RSV)
    assert "awg-bot.service" in mk.env_values(call) + " ".join(call.argv)


# ── чтения без скрипта ───────────────────────────────────────────────────────
def test_rsv_state_without_the_link_is_all_no_and_runs_no_script(scripts, core_as):
    kernel.Kernel(scripts)
    got = core_as("agent").call("link.gw_rsv_state")
    assert (got.conf, got.up, got.open, got.sources, got.tg) == (False, False, False, (), False), got
    assert scripts.calls(mk.RSV) == []


def test_rsv_state_reads_the_state_file_the_config_and_the_kernel(scripts, core_as):
    kernel.Kernel(scripts).up(mk.RSV_IF)
    scripts.file(mk.RSV_CONF, "[Interface]\nAddress = 198.51.100.9/30\n", 0o600)
    scripts.file(mk.RSV_STATE, "open=1\nsrc=192.0.2.0/24,198.51.100.7,not-a-net\nadmins=192.0.2.10\ntg=1\n")
    got = core_as("agent").call("link.gw_rsv_state")
    assert (got.conf, got.up, got.open, got.sources, got.tg) == \
        (True, True, True, ("192.0.2.0/24", "198.51.100.7/32"), True), got
    assert scripts.calls(mk.RSV) == []


def test_rsv_state_of_a_closed_link_without_the_bot_exit(scripts, core_as):
    kernel.Kernel(scripts)
    scripts.file(mk.RSV_CONF, "[Interface]\nAddress = 198.51.100.9/30\n", 0o600)
    scripts.file(mk.RSV_STATE, "open=0\nsrc=\nadmins=\ntg=0\n")
    got = core_as("agent").call("link.gw_rsv_state")
    assert (got.conf, got.up, got.open, got.sources, got.tg) == (True, False, False, (), False), got


def test_rsv_state_of_an_unreadable_state_file_is_failed_read(scripts, core_as):
    kernel.Kernel(scripts)
    scripts.unreadable(mk.RSV_STATE)
    outcome.assert_refusal(core_as("agent").refused("link.gw_rsv_state"), "failed", "read")


def test_transfer_is_the_sum_over_the_peers(core_system, core_gateway, core_as):
    k = kernel.Kernel(core_system)
    k.up(mk.RSV_IF, peers={kernel.key(1): {"rx": 100, "tx": 10}, kernel.key(2): {"rx": 5, "tx": 1}})
    got = core_as("agent").call("link.gw_rsv_transfer")
    assert (got.present, got.rx, got.tx) == (True, 105, 11), got


def test_transfer_without_the_link_is_not_present(core_system, core_gateway, core_as):
    kernel.Kernel(core_system)
    got = core_as("agent").call("link.gw_rsv_transfer")
    assert (got.present, got.rx, got.tx) == (False, 0, 0), got


def test_transfer_of_a_link_without_traffic_is_present_and_zero(core_system, core_gateway, core_as):
    kernel.Kernel(core_system).up(mk.RSV_IF, peers={kernel.key(1): {}})
    got = core_as("agent").call("link.gw_rsv_transfer")
    assert (got.present, got.rx, got.tx) == (True, 0, 0), got

"""`link`, сторона шлюза: уборка на старте, юнит обвязки, который не прочитан, и таблица аплинка.

Цена ошибки: уборка после открытия сокета, снёсшая конфиг идущего вызова, — скрипт получает
путь без файла и отказывает постановке линка; юнит, который не прочитан, отданный скрипту
пустыми строками, — скрипт идёт с умолчаниями и сверяет конфиг не с тем, с чем стартует
обвязка; таблица аплинка 254 у скрипта — маршрут по умолчанию основной таблицы шлюза уходит в
аплинк, шлюз без сети.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.link.model import GwEnv

from tests5.core.link import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


TMP = "/var/lib/awg-core/link"
TEXT = "[Interface]\nAddress = 198.51.100.2/30\n"


# ── уборка на старте ─────────────────────────────────────────────────────────
def test_the_start_sweep_leaves_the_config_files_of_this_process(scripts, core_as):
    own = f"{TMP}/link-{os.getpid()}-7.conf"
    other = f"{TMP}/uplink-{os.getpid() + 1}-7.conf"
    scripts.file(own, TEXT, 0o600)
    scripts.file(other, TEXT, 0o600)
    core_as("agent").call("link.gw_state")
    assert scripts.exists(own), "уборка сняла конфиг вызова этого процесса"
    assert not scripts.exists(other), "конфиг прежнего процесса пережил старт"


# ── юнит обвязки не прочитан ─────────────────────────────────────────────────
def test_link_apply_with_an_unreadable_unit_is_failed_read_and_runs_nothing(scripts, core_as):
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    err = core_as("agent").refused("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_refusal(err, "failed", "read")
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("commit", [True, False])
def test_uplink_end_with_an_unreadable_unit_is_failed_read_and_runs_nothing(scripts, core_as, commit):
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out="uplink: unchanged\n")
    err = core_as("agent").refused("link.gw_uplink_end", uplink_if="awg0", commit=commit)
    outcome.assert_refusal(err, "failed", "read")
    assert scripts.calls(mk.GW) == []


def test_link_apply_without_a_unit_still_runs(scripts, core_as):
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_ran(ran, "ok", how="unchanged")


# ── таблица аплинка ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("table", [253, 254, 255])
def test_link_apply_with_a_kernel_uplink_table_is_invalid_and_runs_nothing(scripts, core_as, table):
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    err = core_as("agent").refused("link.gw_link_apply", conf=mk.conf(), iface_nets=(),
                                   extra=GwEnv(uplink_table=table))
    outcome.assert_refusal(err, "invalid", "range")
    assert err.data.get("path") == "uplink_table", err
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("table", [253, 254, 255])
def test_join_finish_with_a_kernel_uplink_table_is_invalid_and_starts_no_job(scripts, core_as, table):
    err = core_as("agent").refused("link.gw_join_finish", channel_port=None, extra=GwEnv(uplink_table=table))
    outcome.assert_refusal(err, "invalid", "range")
    assert err.data.get("path") == "uplink_table", err
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("table", [252, 256])
def test_an_uplink_table_next_to_the_kernel_tables_reaches_the_script(scripts, core_as, table):
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=(),
                                extra=GwEnv(uplink_table=table))
    outcome.assert_ran(ran, "ok", how="unchanged")
    [call] = scripts.calls(mk.GW)
    assert str(table) in mk.env_values(call)

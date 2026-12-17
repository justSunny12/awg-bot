"""Срез `systemctl stop | restart` над юнитом — одной формой во всех местах службы хоста:
`timeout{why: unit, program: systemctl, seconds}`, а не `failed{why: timeout}`; отказ кодом —
`failed{why: <шаг>, program: systemctl, code, detail}`, где `detail` — вывод ошибок, а нет его —
обычный вывод.

Цена ошибки: срез, отданный как `failed`, агент читает «исход известен — не удалось», хотя
systemd ещё останавливает или перезапускает юнит; отказ без текста обычного вывода оставляет
администратора без единственной строки systemd о причине.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.dns.model import SmbService
from awgbot.core.route.model import DomainList
from awgbot.core.dns import records
from awgbot.core.iface import life
from awgbot.core.route import ops as route_ops
from tests5.core.dns._make import ADMIN_CONF, ADMIN_UNIT
from tests5.core.iface import _make as mk
from tests5.core.route import _make as route_mk
from tests5.kit.core import contract, outcome

TOKEN = "123456789:DUMMY_DUMMY_DUMMY_DUMMY_AAAA"
ENV = "/etc/awg-bot/core/bot.env"
SAID = "See system logs and 'systemctl status' for details."


def _unit_cut(err):
    outcome.assert_refusal(err, "timeout", "unit", program="systemctl")
    assert isinstance(err.data.get("seconds"), int) and err.data["seconds"] > 0, err
    assert "detail" not in err.data, err


# ── срез по сроку ────────────────────────────────────────────────────────────

def test_a_retire_whose_unit_stop_outlives_its_term_is_a_unit_cut_and_still_off_autostart(core_system, core_as,
                                                                                         core_scaled):
    core_scaled(life.READ_S)
    k = mk.server(core_system)
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text(addrs=("10.8.2.1/24",), port=42000), 0o600)
    k.up("awg1", addrs=["10.8.2.1/24"], port=42000)
    core_system.program("systemctl", hang=True, has=["stop", "awg-quick@awg1"])
    _unit_cut(core_as("agent").refused("iface.retire", iface="awg1"))
    assert k.units()["awg-quick@awg1.service"]["enabled"] is False, "срез остановки бросил снятие с автозагрузки"
    assert k.quick() == [], "awg-quick down рядом с идущей остановкой юнита"


def test_records_whose_restart_outlives_its_term_are_a_unit_cut_and_the_previous_file_comes_back(
        core_system, core_as, core_scaled):
    core_scaled(records.RELOAD_S)
    core_system.file(ADMIN_CONF, "listen-address=10.255.53.53\nserver=10.8.1.1\n")
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    core_system.program("systemctl", out="active\n")
    files = core_system.tree("/etc")
    core_system.program("systemctl", hang=True, has=["restart", ADMIN_UNIT])
    err = core_as("agent").refused("dns.records_put", services=(SmbService("NAS", "nas", "10.240.1.10", 445),),
                                   nets=("10.8.1.0/24",), digest="0123456789abcdef")
    _unit_cut(err)
    assert core_system.tree("/etc") == files


def test_lists_whose_restart_outlives_its_term_are_a_unit_cut_and_the_previous_config_comes_back(
        core_system, core_as, core_scaled):
    core_scaled(route_ops.READ_S)
    route_mk.host(core_system)
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    files = core_system.tree("/etc")
    core_system.program("systemctl", hang=True, has=["restart", "awgbot-dns"])
    _unit_cut(agent.refused("route.domains_put", lists=(DomainList("vpn_base", ("ozon.ru",)),)))
    assert core_system.tree("/etc") == files


# ── отказ кодом: текст systemd ───────────────────────────────────────────────

def test_a_refused_restart_without_errors_carries_the_ordinary_output(core_system, core_as):
    core_system.install("systemctl")
    core_system.program("systemctl", code=1, out=SAID + "\n", has=["restart", "awg-bot.service"])
    err = core_as("agent").refused("unit.restart", name="awg-bot.service")
    outcome.assert_refusal(err, "failed", "restart", program="systemctl", code=1)
    assert SAID in str(err.data.get("detail", "")), err


@pytest.mark.parametrize("verb", ["enable", "restart"])
def test_a_refused_adapter_step_without_errors_carries_the_ordinary_output(core_system, core_as, verb):
    core_system.install("systemctl")
    core_system.program("systemctl", code=1, out=SAID + "\n", has=[verb, "awg-bot.service"])
    fd = contract.scratch_fd((TOKEN + "\n").encode())
    try:
        err = core_as("agent").refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "failed", verb, program="systemctl", code=1)
    assert SAID in str(err.data.get("detail", "")), err


def test_a_refused_adapter_stop_without_errors_carries_the_ordinary_output(core_system, core_as):
    core_system.install("systemctl")
    core_system.file(ENV, f"BOT_TOKEN={TOKEN}\n", 0o600)
    core_system.program("systemctl", code=1, out=SAID + "\n", has=["stop", "awg-bot.service"])
    err = core_as("agent").refused("unit.adapter_off", adapter="telegram")
    outcome.assert_refusal(err, "failed", "stop", program="systemctl", code=1)
    assert SAID in str(err.data.get("detail", "")), err
    assert core_system.exists(ENV)

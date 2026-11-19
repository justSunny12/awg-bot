"""`link`: стоящие конфиги шлюза (`gw_link_get`), вид конфига у каждого шага, ключи признания без
юнита обвязки, исход полной обвязки (`gw_reassert`), метка выпуска на чистом хосте.

Цена ошибки: стоящий конфиг, отданный с `PostUp` или без закрытого ключа, — агент собирает
откат или ключ канала из чужого текста; конфиг аплинка с `Table = off`, принятый шагом линка, —
линк уводит весь трафик шлюза в туннель; ключи признания, «записанные» без юнита, — обвязка
поднимается с прежними; причина отказа обвязки без кода — администратор чинит не то.
"""
from __future__ import annotations

import fcntl
import os
from datetime import datetime

import pytest

from awgbot.core.link.model import UplinkKeys

from tests5.core.link import _make as mk
from tests5.kit.core import outcome

UNIT_ENV = {"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1"}
LINK_TEXT = (f"# awg-bot: контракт линка 7\n[Interface]\nPrivateKey = {mk.PRIV}\nAddress = 198.51.100.2/30\n\n"
             f"[Peer]\nPublicKey = {mk.PEER_PUB}\nAllowedIPs = 198.51.100.1/32\nEndpoint = 203.0.113.1:51001\n")
UPLINK_TEXT = (f"[Interface]\nPrivateKey = {mk.PRIV}\nAddress = 198.51.100.6/30\nTable = off\n"
               "PostUp = ip rule add fwmark 0x1 table 51820\nPostDown = ip rule del fwmark 0x1 table 51820\n\n"
               f"[Peer]\nPublicKey = {mk.PEER_PUB}\nAllowedIPs = 0.0.0.0/0\nEndpoint = 203.0.113.1:51820\n")


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


def _lines(conf):
    return {(ln.section, ln.key): ln.value for ln in conf.lines}


# ── gw_link_get ──────────────────────────────────────────────────────────────
def test_the_standing_link_config_is_given_by_lines_with_its_keys_and_stamp(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(f"{mk.AWG_DIR}/awglink1.conf", LINK_TEXT, 0o600)
    got = core_as("agent").call("link.gw_link_get", kind="link")
    assert (got.kind, got.stamp) == ("link", "7"), got
    lines = _lines(got)
    assert lines[("Interface", "PrivateKey")] == mk.PRIV and lines[("Peer", "PublicKey")] == mk.PEER_PUB
    assert lines[("Peer", "Endpoint")] == "203.0.113.1:51001"


def test_without_the_unit_the_link_config_is_the_default_one(scripts, core_as):
    scripts.file(f"{mk.AWG_DIR}/awglink.conf", LINK_TEXT, 0o600)
    got = core_as("agent").call("link.gw_link_get", kind="link")
    assert got is not None and _lines(got)[("Interface", "Address")] == "198.51.100.2/30"


def test_the_uplink_config_comes_without_the_policy_lines_the_script_adds(scripts, core_as):
    scripts.file(mk.GW_STATUS, mk.gw_status(GW_STATUS="confirmed", UPLINK_IF="awg5", ROUTER="192.0.2.254"))
    scripts.file(f"{mk.AWG_DIR}/awg5.conf", UPLINK_TEXT, 0o600)
    got = core_as("agent").call("link.gw_link_get", kind="uplink")
    lines = _lines(got)
    assert lines[("Interface", "Table")] == "off" and lines[("Peer", "AllowedIPs")] == "0.0.0.0/0"
    assert not any(ln.key in ("PostUp", "PostDown") for ln in got.lines), got


def _kernel_interfaces(system, endpoints):
    """`awg` ядра шлюза: интерфейсы и хост Endpoint первого пира каждого."""
    system.program("awg", out=" ".join(endpoints) + "\n", args=["show", "interfaces"])
    for name, endpoint in endpoints.items():
        system.program("awg", out=f"{mk.PEER_PUB}\t{endpoint}\n", args=["show", name, "endpoints"])


def test_without_the_uplink_in_the_status_it_is_the_interface_to_the_same_server_as_the_link(scripts, core_as):
    """Итог обвязки аплинк не назвал (обвязка прежнего образца, файл ещё не дописан): аплинк —
    интерфейс, чей Endpoint — тот же сервер, что у линка, а не конфиг по умолчанию."""
    scripts.file(mk.GW_STATUS, mk.gw_status(GW_STATUS="confirmed", ROUTER="192.0.2.254"))
    scripts.file(f"{mk.AWG_DIR}/awg7.conf", UPLINK_TEXT, 0o600)
    scripts.file(f"{mk.AWG_DIR}/awg0.conf", LINK_TEXT.replace("198.51.100.2/30", "198.51.100.10/30"), 0o600)
    _kernel_interfaces(scripts, {"awglink": "203.0.113.1:51001", "wgother": "198.51.100.77:51820",
                                 "awg7": "203.0.113.1:51820"})
    got = core_as("agent").call("link.gw_link_get", kind="uplink")
    assert got is not None and _lines(got)[("Interface", "Address")] == "198.51.100.6/30", got


def test_without_a_status_file_the_only_other_interface_is_the_uplink(scripts, core_as):
    """Файла итога ещё нет: единственный интерфейс AWG, кроме линка и линка к резерву, — аплинк."""
    scripts.file(f"{mk.AWG_DIR}/awg3.conf", UPLINK_TEXT, 0o600)
    _kernel_interfaces(scripts, {"awglink": "203.0.113.1:51001", "awgrsv": "198.51.100.1:51820",
                                 "awg3": "203.0.113.9:51820"})
    got = core_as("agent").call("link.gw_link_get", kind="uplink")
    assert got is not None and _lines(got)[("Interface", "Table")] == "off", got


def test_when_the_kernel_does_not_say_the_uplink_config_is_the_default_one(scripts, core_as):
    """Ядро не ответило (или кандидатов несколько с разными серверами) — конфиг по умолчанию,
    как и прежде."""
    scripts.file(f"{mk.AWG_DIR}/awg0.conf", UPLINK_TEXT, 0o600)
    scripts.program("awg", code=1, err="DUMMY: Unable to access interface\n")
    got = core_as("agent").call("link.gw_link_get", kind="uplink")
    assert got is not None and _lines(got)[("Interface", "Address")] == "198.51.100.6/30", got


def test_a_standing_config_with_a_line_outside_the_allow_list_is_failed_read(scripts, core_as):
    scripts.file(f"{mk.AWG_DIR}/awglink.conf", LINK_TEXT.replace("[Peer]", "DNS = 192.0.2.53\n\n[Peer]"), 0o600)
    err = core_as("agent").refused("link.gw_link_get", kind="link")
    outcome.assert_refusal(err, "failed", "read")
    mk.secrets_absent(err.data)


def test_an_unreadable_standing_config_is_failed_read(scripts, core_as):
    scripts.unreadable(f"{mk.AWG_DIR}/awglink.conf")
    outcome.assert_refusal(core_as("agent").refused("link.gw_link_get", kind="link"), "failed", "read")


# ── вид конфига у шага ───────────────────────────────────────────────────────
@pytest.mark.parametrize("op, kind, args", [
    ("link.gw_uplink_begin", "link", {"uplink_if": "awg0", "keys": UplinkKeys(pub=None, prev_pub=None), "wait": 0}),
    ("link.gw_join", "uplink", {"channel_port": None}),
    ("link.gw_rsv_up", "link", {"admin_ips": ()})])
def test_a_conf_of_another_kind_than_the_step_is_invalid_before_any_run(scripts, core_as, op, kind, args):
    before = len(scripts.calls())
    err = core_as("agent").refused(op, conf=mk.conf(kind), **args)
    outcome.assert_refusal(err, "invalid", "shape", path="conf.kind")
    assert len(scripts.calls()) == before


# ── ключи признания без юнита ────────────────────────────────────────────────
def test_keys_without_the_unit_are_invalid_and_the_lock_is_free_after(scripts, core_as):
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    agent = core_as("agent")
    err = agent.refused("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                        keys=UplinkKeys(pub=mk.PEER_PUB, prev_pub=None), wait=5)
    outcome.assert_refusal(err, "invalid", "absent", path="unit")
    assert scripts.calls(mk.GW) == [] and not scripts.exists(mk.UNIT)
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()), "ok", how="unchanged")


def test_no_keys_and_no_unit_begin_without_touching_the_unit(scripts, core_as):
    """Сопряжение: юнита ещё нет и ставить в него нечего — начало идёт без него."""
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    agent = core_as("agent")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                                  keys=UplinkKeys(pub=None, prev_pub=None), wait=5), "ok", how="installed")
    assert not scripts.exists(mk.UNIT)
    mk.answer(scripts, mk.GW, out="uplink: committed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=True), "ok", how="committed")


# ── gw_reassert ──────────────────────────────────────────────────────────────
def test_reassert_is_a_restart_of_the_unit_and_done(scripts, core_as):
    outcome.assert_ran(core_as("agent").call("link.gw_reassert"), "ok", how="done")
    assert [c.args for c in scripts.calls("systemctl")] == [("restart", "awg-link-gw.service")]


@pytest.mark.parametrize("status, why", [({"LAN_ERROR": "lan_no_subnet"}, "lan_no_subnet"),
                                         ({"LAN_ERROR": "порт 53 занят"}, "unknown"), (None, "unknown")])
def test_a_failed_unit_is_refused_with_the_code_of_its_summary(scripts, core_as, status, why):
    scripts.program("systemctl", code=1, err="Job for awg-link-gw.service failed.\n", has=["restart"])
    if status is not None:
        scripts.file(mk.GW_STATUS, mk.gw_status(GW_STATUS="confirmed", **status))
    outcome.assert_ran(core_as("agent").call("link.gw_reassert"), "refused", why=why)


# ── метка выпуска на чистом хосте ────────────────────────────────────────────
def test_the_release_mark_is_written_where_the_binding_directory_is_not_there_yet(scripts, core_as):
    scripts.remove("/etc/awg-gw")
    agent = core_as("agent")
    assert agent.call("link.gw_issued_put", at="2026-11-19T12:00:00+00:00") is True
    assert scripts.read(mk.ISSUED).strip() == str(int(datetime.fromisoformat("2026-11-19T12:00:00+00:00")
                                                      .timestamp())).encode()
    assert scripts.mode(mk.ISSUED) & 0o077 == 0


# ── уборка на старте ─────────────────────────────────────────────────────────
LOCK = "/run/awg-gw-apply.lock"
TEMP = "/var/lib/awg-core/link/link-1-1.conf"
COPY = "/etc/awg-gw/.conf-in.AbC123"


def test_the_start_takes_away_key_files_left_by_an_interrupted_run(scripts, core_as):
    scripts.file(TEMP, LINK_TEXT, 0o600)
    scripts.file(COPY, LINK_TEXT, 0o600)
    scripts.file("/etc/awg-gw/gateway.status", mk.gw_status(LINK="up"))
    core_as("agent").call("link.gw_state")
    assert not scripts.exists(TEMP) and not scripts.exists(COPY), "файл с ключом линка пережил старт"
    assert scripts.exists("/etc/awg-gw/gateway.status")


def test_the_start_with_nothing_left_does_not_take_the_binding_lock(scripts, core_as):
    core_as("agent").call("link.gw_state")
    assert not scripts.exists(LOCK), "старт взял замок обвязки, хотя убирать было нечего"


def test_a_copy_held_by_a_foreign_run_is_left_at_the_start(scripts, core_as):
    scripts.file(COPY, LINK_TEXT, 0o600)
    fd = os.open(scripts.path(LOCK), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)                   # прогон юнита обвязки держит замок
        core_as("agent").call("link.gw_state")
        assert scripts.exists(COPY), "копию идущего прогона убрали у него из-под рук"
    finally:
        os.close(fd)


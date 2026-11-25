"""Сверка пиров-зондов на основном интерфейсе AWG и сбои соседей в такте с парой."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.quorum.model import PEERS_SYNC_S
from awgbot.agent.wire.quorum import addrs as qaddrs
from tests5.reserve.qprobe._make import IFACE, Rig, codes, key, make, watched

FOREIGN = key(0xD1)
DEVICE = key(0xD2)


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _later(rig: Rig, seconds: float = PEERS_SYNC_S) -> None:
    rig.mark()
    rig.shift(seconds)
    rig.side.tick()


@pytest.mark.parametrize("line", ["a", "b"])
def test_responder_address_goes_before_the_first_probe_peer(tmp_path: Path, line: str) -> None:
    """Цена ошибки: без адреса ответчика служба хоста не примет ни одного пира-зонда."""
    rig = make(tmp_path, line=line)
    me: Any = line
    rig.side.tick()
    acts = rig.acts()
    assert acts == ["addr_put", "probe_put", "probe_put", "probe_put"]
    assert rig.pargs("addr_put") == [{"iface": IFACE, "cidr": qaddrs.responder_cidr(me)}]
    assert [n.addr for n in rig.rec().nodes] == [qaddrs.node_addr(me, n.node) for n in rig.rec().nodes]
    assert rig.pargs("probe_put") == [{"iface": IFACE, "pub": n.pub, "psk": n.psk, "address": n.addr}
                                      for n in rig.rec().nodes]


def test_standing_probe_with_its_address_is_not_put_again(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    _later(rig)
    assert "show" in rig.pops() and rig.pops("probe_put", "drop", "addr_drop") == []


def test_extra_probe_and_probe_with_another_address_are_dropped_and_device_stays(tmp_path: Path) -> None:
    """Цена ошибки: чужой ключ с адресом блока зондов голосует за узел состава; снятый пир устройства — человек без
    связи."""
    rig = make(tmp_path)
    rig.side.tick()
    moved = rig.node("a1")
    rig.live[FOREIGN] = ("169.254.88.40/32",)
    rig.live[DEVICE] = ("10.8.1.5/32",)
    rig.live[moved.pub] = ("169.254.88.50/32",)
    _later(rig)
    assert {a["pub"] for a in rig.pargs("drop")} == {FOREIGN, moved.pub}
    assert rig.pargs("probe_put") == [{"iface": IFACE, "pub": moved.pub, "psk": moved.psk, "address": moved.addr}]
    assert DEVICE in rig.live and FOREIGN not in rig.live


def test_responder_address_of_the_other_line_leaves_after_extras_and_before_mine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    left = str(qaddrs.responder_cidr("b"))
    rig.if_addrs.append(left)
    rig.live[FOREIGN] = ("169.254.88.70/32",)
    rig.side.tick()
    acts = rig.acts()
    assert acts[:3] == ["drop", "addr_drop", "addr_put"]
    assert rig.pargs("addr_drop") == [{"iface": IFACE, "cidr": left}]
    _later(rig)
    assert rig.pops("addr_drop") == [], "адрес своей линии снят"
    assert str(qaddrs.responder_cidr("a")) in rig.if_addrs and left not in rig.if_addrs


def test_sync_waits_for_its_period(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    _later(rig, PEERS_SYNC_S - 1)
    assert "show" not in rig.pops()
    _later(rig, 1)
    assert "show" in rig.pops()


def test_new_generation_syncs_at_once(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.members(g=2)
    _later(rig, 0)
    assert "show" in rig.pops()


def test_changed_nodes_sync_at_once(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.members("a", "b", "a1", "a2")
    _later(rig, 0)
    assert [a["pub"] for a in rig.pargs("probe_put")] == [rig.node("a2").pub]


def test_failed_sync_repeats_after_the_period_and_not_sooner(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.breaks("peers.show")
    rig.side.tick()
    rig.mends("peers.show")
    _later(rig, 0)
    assert "show" not in rig.pops()
    _later(rig, PEERS_SYNC_S - 1)
    assert "show" not in rig.pops()
    _later(rig, 1)
    assert rig.acts() == ["addr_put", "probe_put", "probe_put", "probe_put"]


@pytest.mark.parametrize("case", ["show", "addrs", "no_main"])
def test_unknown_interface_state_touches_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                 case: str) -> None:
    """«Не узнать» — не «пиров нет»: по сорвавшемуся чтению ничего не снимается и не кладётся."""
    rig = make(tmp_path)
    rig.live[FOREIGN] = ("169.254.88.40/32",)
    if case == "no_main":
        rig.no_main = True
    else:
        rig.breaks(f"peers.{case}")
    rig.side.tick()
    assert rig.acts() == [] and FOREIGN in rig.live
    assert codes(caplog).count("probe_peers_read") == 1


@pytest.mark.parametrize("op, code, times", [("drop", "probe_peer_drop", 1), ("addr_drop", "probe_addr_drop", 1),
                                             ("addr_put", "probe_addr_put", 1), ("probe_put", "probe_peer_put", 3)])
def test_failed_step_does_not_stop_the_others(tmp_path: Path, caplog: pytest.LogCaptureFixture, op: str, code: str,
                                              times: int) -> None:
    rig = make(tmp_path)
    rig.if_addrs.append(str(qaddrs.responder_cidr("b")))
    rig.live[FOREIGN] = ("169.254.88.70/32",)
    rig.breaks(f"peers.{op}")
    rig.side.tick()
    assert rig.acts() == ["drop", "addr_drop", "addr_put", "probe_put", "probe_put", "probe_put"]
    assert codes(caplog).count(code) == times
    assert len(rig.words()) == 1, "такт не дошёл до слова"


@pytest.mark.parametrize("what, code", [
    ("lead.proposed", "probe_lead"), ("peers.ifaces", "probe_peers_read"), ("peers.addrs", "probe_peers_read"),
    ("peers.show", "probe_peers_read"), ("peers.drop", "probe_peer_drop"), ("peers.addr_put", "probe_addr_put"),
    ("peers.probe_put", "probe_peer_put"), ("peers.params", "probe_params"), ("addrs.own_ip", "probe_params"),
    ("session.say", "qprobe_say")])
def test_neighbour_failure_never_leaves_the_tick(tmp_path: Path, caplog: pytest.LogCaptureFixture, what: str,
                                                 code: str) -> None:
    """Цена ошибки: один сбой соседа останавливает такт кворума целиком."""
    rig = make(tmp_path)
    rig.live[FOREIGN] = ("169.254.88.40/32",)
    rig.breaks(what)
    rig.side.tick()
    rig.side.tick()
    assert code in codes(caplog)

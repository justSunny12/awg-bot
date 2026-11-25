"""Ключи зондов узлов своей линии: запись `rsv_probes` по предложенному составу."""
from __future__ import annotations

import base64
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

import pytest
from nacl.public import PrivateKey

from awgbot.agent.wire.quorum import addrs as qaddrs
from tests5.reserve.qprobe._make import codes, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


@pytest.mark.parametrize("line", ["a", "b"])
def test_first_tick_makes_a_node_per_member_in_order(tmp_path: Path, line: str) -> None:
    """Цена ошибки: узел состава без ключа зонда не видит сервер и считается «не вижу»."""
    rig = make(tmp_path, line=line)
    order = (line, rig.other, f"{line}2", f"{line}1")
    me: Any = line
    rig.members(*order)
    rig.side.tick()
    rec = rig.rec()
    assert rec.l == line and rec.mine is None
    assert tuple(n.node for n in rec.nodes) == order
    assert [n.addr for n in rec.nodes] == [qaddrs.node_addr(me, n) for n in order]
    assert len({n.priv for n in rec.nodes}) == 4 and len({n.pub for n in rec.nodes}) == 4
    assert len({n.psk for n in rec.nodes}) == 4
    for n in rec.nodes:
        assert bytes(PrivateKey(base64.b64decode(n.priv)).public_key) == base64.b64decode(n.pub), "пара не настоящая"
        assert n.created == rig.clock.moment()


def test_second_tick_without_change_writes_nothing(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    writes = rig.state.writes
    rig.side.tick()
    rig.side.tick()
    assert rig.state.writes == writes


def test_new_gateway_is_added_and_old_keys_stay(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: смена состава меняет ключи всем — зонды всех узлов слепнут до новых документов."""
    rig = make(tmp_path)
    rig.side.tick()
    before = rig.rec().nodes
    rig.members("a", "b", "a1", "a2")
    rig.side.tick()
    after = rig.rec().nodes
    assert after[:3] == before
    assert after[3].node == "a2" and after[3].addr == qaddrs.node_addr("a", "a2")
    assert codes(caplog).count("probes_nodes") == 2


def test_gone_gateway_loses_its_node(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.members("a", "b", "a1", "a2")
    rig.side.tick()
    before = rig.rec().nodes
    rig.members("a", "b", "a2")
    rig.side.tick()
    assert rig.rec().nodes == (before[0], before[1], before[3])


def test_own_probe_survives_a_members_change(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.qprobe_in(rig.word())
    mine = rig.rec().mine
    assert mine is not None
    rig.members("a", "b", "a1", "a3")
    rig.side.tick()
    rig.members("a", "b")
    rig.side.tick()
    assert rig.rec().mine == mine and len(rig.rec().nodes) == 2


def test_spoiled_record_is_told_once_and_nodes_are_made_anew(tmp_path: Path,
                                                             caplog: pytest.LogCaptureFixture) -> None:
    """Запись — секрет вне копии: её порча — новые ключи, а не отказ."""
    rig = make(tmp_path)
    rig.side.tick()
    old = {n.pub for n in rig.rec().nodes}
    rig.spoil()
    rig.restart()
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("probes_bad") == 1
    assert len(rig.rec().nodes) == 3 and not old & {n.pub for n in rig.rec().nodes}


def test_record_of_the_other_line_is_replaced(tmp_path: Path) -> None:
    """Цена ошибки: ключи прежней пары другой линии встают пирами с адресами не своей сети."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    left = replace(rig.rec(), l="b")
    rig.plant(left)
    rig.restart()
    rig.side.tick()
    rec = rig.rec()
    assert rec.l == "a" and rec.mine is None
    assert not {n.pub for n in left.nodes} & {n.pub for n in rec.nodes}


@pytest.mark.parametrize("case", ["none", "foreign"])
def test_without_members_of_my_line_nothing_happens(tmp_path: Path, case: str) -> None:
    rig = make(tmp_path)
    if case == "none":
        rig.no_members()
    else:
        rig.members("b", "a", "b1", l="b")
    rig.side.tick()
    assert rig.raw() is None and rig.pops() == [] and rig.words() == [] and rig.state.writes == 0


def test_node_without_a_place_in_the_plan_is_skipped_and_told_once(tmp_path: Path,
                                                                    caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.members("a", "b", "b7", "a1")
    rig.side.tick()
    rig.side.tick()
    assert [n.node for n in rig.rec().nodes] == ["a", "b", "a1"]
    assert codes(caplog).count("probes_node") == 1


def test_write_refusal_leaves_the_tick_with_no_peers_and_no_word(tmp_path: Path) -> None:
    """Отказ базы — не сбой соседа: его видит вызывающий; пиров по незаписанным ключам нет."""
    rig = make(tmp_path)
    rig.state.fail_put = True
    with pytest.raises(sqlite3.OperationalError) as caught:
        rig.side.tick()
    assert rig.raw() is None and rig.acts() == [] and rig.words() == []
    rig.state.fail_put = False
    rig.side.tick()
    assert not [s for s in rig.secrets() if s in str(caught.value)]
    assert len(rig.rec().nodes) == 3

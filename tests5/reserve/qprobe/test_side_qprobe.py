"""Слово `qprobe` в обе стороны и параметры зонда узлу."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.quorum.probe_side import probe_text
from awgbot.agent.wire.gwchan import check_conf
from awgbot.agent.wire.gwchan.doc import QuorumPoint, QuorumSection
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum.words import AwgOpt
from tests5.reserve.qprobe._make import (OWN, PEER_IP, PORT, ROW_HOST, SRV_PUB, ST_HOST, codes, key, lines, make,
                                         peer_st, watched)


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


# ── слово второму серверу ────────────────────────────────────────────────────
@pytest.mark.parametrize("line", ["a", "b"])
def test_word_carries_the_probe_of_the_second_server(tmp_path: Path, line: str) -> None:
    """Цена ошибки: второй сервер без зонда к моему ответчику — голос «не вижу» о живом сервере."""
    rig = make(tmp_path, line=line)
    rig.members(g=4)
    rig.side.tick()
    (w,) = rig.words()
    node = rig.node(rig.other)
    me: Any = line
    assert (w.l, w.g) == (line, 4)
    assert w.probe.addr == qaddrs.node_addr(me, rig.other) == node.addr
    assert (w.probe.priv, w.probe.psk) == (node.priv, node.psk)
    assert w.probe.peer_pub == SRV_PUB and w.probe.endpoint == f"{OWN}:{PORT}"
    assert w.probe.allowed == qaddrs.responder_addr(me)
    assert w.probe.opts == (AwgOpt("Jc", "4"), AwgOpt("H1", "77"))


def test_foreign_and_empty_options_stay_out_of_the_word(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.opts = (("Jc", "4"), ("Zz", "1"), ("S1", ""), ("I1", "<b 0x01>"))
    rig.side.tick()
    assert rig.words()[0].probe.opts == (AwgOpt("Jc", "4"), AwgOpt("I1", "<b 0x01>"))


def test_second_tick_says_nothing(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 1


@pytest.mark.parametrize("what", ["port", "own_ip", "g"])
def test_changed_probe_or_generation_is_said_again(tmp_path: Path, what: str) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    if what == "port":
        rig.port = 444
    elif what == "own_ip":
        rig.own_ip("192.0.2.77")
    else:
        rig.members(g=2)
    rig.mark()
    rig.side.tick()
    rig.side.tick()
    (w,) = rig.words()
    assert (w.g, w.probe.endpoint) == {"port": (1, f"{OWN}:444"), "own_ip": (1, f"192.0.2.77:{PORT}"),
                                       "g": (2, f"{OWN}:{PORT}")}[what]


def test_unsent_word_is_tried_again(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.say_out = False
    rig.side.tick()
    assert rig.words() == []
    rig.say_out = True
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 1


def test_failed_say_is_told_once_and_the_next_tick_sends(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.breaks("session.say")
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("qprobe_say") == 1
    rig.mends("session.say")
    rig.side.tick()
    assert len(rig.words()) == 1


@pytest.mark.parametrize("case", ["own_ip", "port", "params"])
def test_without_probe_params_there_is_no_word(tmp_path: Path, case: str) -> None:
    rig = make(tmp_path)
    if case == "own_ip":
        rig.own_ip(None)
    elif case == "port":
        rig.port = None
    else:
        rig.breaks("peers.params")
    rig.side.tick()
    rig.side.tick()
    assert rig.words() == [] and len(rig.rec().nodes) == 3


def test_new_session_gets_the_word_once_more(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.session_new()
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 2 and rig.words()[0] == rig.words()[1]


def test_restart_says_the_word_once_with_the_same_keys(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    before = rig.rec()
    rig.restart()
    rig.mark()
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 1 and rig.rec() == before


# ── параметры зонда узлу ─────────────────────────────────────────────────────
def test_probe_for_the_server_and_for_its_clone(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    node = rig.node("a1")
    h, r = rig.side.probe_for("a1", "h"), rig.side.probe_for("a1", "r")
    assert (h.addr, h.priv, h.psk, h.peer_pub) == (node.addr, node.priv, node.psk, SRV_PUB)
    assert (h.allowed, h.endpoint) == (qaddrs.responder_addr("a"), f"{OWN}:{PORT}")
    assert (r.allowed, r.endpoint) == (qaddrs.responder_addr("a", clone=True), f"{PEER_IP}:{PORT}")
    assert rig.side.probe_for("a1", "h", "203.0.113.77").endpoint == f"203.0.113.77:{PORT}"


def test_probe_for_unknown_node_or_without_pair_is_none(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.probe_for("a9", "h") is None
    rig.unpair()
    assert rig.side.probe_for("a1", "h") is None


def test_probe_for_answers_inside_a_foreign_transaction(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    with rig.kernel.tx(immediate=True, owner="reserve"):
        assert rig.side.probe_for("a1", "h") is not None


def test_probe_text_passes_the_section_check(tmp_path: Path) -> None:
    """Цена ошибки: шлюз отвергает раздел `quorum` целиком и остаётся без зонда."""
    rig = make(tmp_path)
    rig.side.tick()
    p = rig.side.probe_for("a1", "h")
    text = probe_text(p)
    sec: Any = QuorumSection
    checked = check_conf.check_quorum(sec(l="a", g=1, members=("a", "b", "a1"), t=2, port=8789, e=1,
                                          probes={"h": text}, point=QuorumPoint(x=0, y="", q_gen=0, qf=""),
                                          timing={}))
    assert "h" in checked.probes
    assert "PresharedKey = " in text and text.startswith("[Interface]\n") and text.endswith("\n")
    assert "PresharedKey" not in probe_text(replace(p, psk=None))


# ── слово второго сервера ────────────────────────────────────────────────────
def test_accepted_word_is_kept_and_nodes_stay(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    nodes = rig.rec().nodes
    w = rig.word(g=5)
    assert rig.side.qprobe_in(w) is True
    mine = rig.rec().mine
    assert mine is not None and (mine.l, mine.g, mine.probe, mine.at) == ("b", 5, w.probe, rig.clock.moment())
    assert rig.rec().nodes == nodes
    assert codes(caplog).count("qprobe_in") == 1


def test_same_word_again_writes_nothing_and_new_params_replace(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    writes = rig.state.writes
    assert rig.side.qprobe_in(rig.word()) is True
    assert rig.state.writes == writes
    fresh = rig.word(priv=key(0xC7))
    assert rig.side.qprobe_in(fresh) is True
    mine = rig.rec().mine
    assert mine is not None and mine.probe == fresh.probe


@pytest.mark.parametrize("over, code, what", [
    ({"addr": "192.0.2.50"}, "qprobe_form", "addr"),
    ({"allowed": "192.0.2.51"}, "qprobe_form", "allowed"),
    ({"opts": (AwgOpt("Zz", "1"),)}, "qprobe_form", "opts"),
    ({"opts": (AwgOpt("Jc", "1"), AwgOpt("Jc", "2"))}, "qprobe_form", "opts"),
    ({"endpoint": PEER_IP}, "qprobe_form", "endpoint"),
    ({"endpoint": "203.0.113.99:51820"}, "qprobe_host", "")])
def test_refused_params_are_answered_and_change_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                        over: dict[str, Any], code: str, what: str) -> None:
    """Цена ошибки: слово второй стороны направляет мой зонд (ключи, рукопожатия) на чужой адрес."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    before = rig.raw()
    assert rig.side.qprobe_in(rig.word(**over)) is True
    assert rig.raw() == before
    (line,) = lines(caplog, code)
    assert not what or what in line


@pytest.mark.parametrize("host", [ST_HOST, ROW_HOST, PEER_IP])
def test_host_is_accepted_from_each_source(tmp_path: Path, host: str) -> None:
    rig = make(tmp_path)
    w = rig.word(endpoint=f"{host}:51820")
    assert rig.side.qprobe_in(w) is True
    mine = rig.rec().mine
    assert mine is not None and mine.probe.endpoint == f"{host}:51820"


def test_host_check_uses_what_is_left(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.st(None)
    rig.breaks("addrs.peer_ip")
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ST_HOST}:51820")) is True
    assert rig.raw() is None and "qprobe_host" in codes(caplog) and "probe_params" in codes(caplog)
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ROW_HOST}:51820")) is True
    assert rig.rec().mine is not None


def test_her_state_that_cannot_be_read_leaves_the_other_sources(tmp_path: Path,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: сбой чтения её `st` уходит маршруту слов — слово `qprobe` теряется вместе с зондом к ней."""
    rig = make(tmp_path)
    rig.breaks("session.peer_st")
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ROW_HOST}:51820")) is True
    mine = rig.rec().mine
    assert mine is not None and mine.probe.endpoint == f"{ROW_HOST}:51820"
    assert [args[1] for args in lines(caplog, "probe_params")] == ["peer_st"]
    with pytest.raises(RuntimeError):
        rig.side.wanted()


def test_her_state_that_cannot_be_read_is_not_a_source(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.breaks("session.peer_st")
    for _ in range(2):
        assert rig.side.qprobe_in(rig.word(endpoint=f"{ST_HOST}:51820")) is True
    assert rig.raw() is None and codes(caplog).count("qprobe_host") == 2
    assert [args[1] for args in lines(caplog, "probe_params")] == ["peer_st"], "раз на эпизод источника"
    rig.st(peer_st())
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ST_HOST}:51820")) is True
    assert rig.rec().mine is not None
    rig.breaks("session.peer_st")
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ST_HOST}:51820", priv=key(0xC7))) is True
    assert [args[1] for args in lines(caplog, "probe_params")] == ["peer_st", "peer_st"]
    assert codes(caplog).count("qprobe_host") == 3


def test_word_about_my_line_and_word_without_pair_are_not_taken(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.side.qprobe_in(rig.word(l="a")) is False
    rig.unpair()
    assert rig.side.qprobe_in(rig.word()) is False
    assert rig.raw() is None and rig.state.writes == 0


def test_word_before_the_first_tick_makes_a_record_and_the_tick_adds_nodes(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.st(peer_st())
    assert rig.side.qprobe_in(rig.word()) is True
    rec = rig.rec()
    assert rec.l == "a" and rec.nodes == () and rec.mine is not None
    rig.side.tick()
    assert len(rig.rec().nodes) == 3 and rig.rec().mine == rec.mine

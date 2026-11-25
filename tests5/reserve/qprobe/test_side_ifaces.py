"""Свои интерфейсы зондов: какие должны стоять (`wanted`) и приведение службы хоста к ним (`apply`)."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

from awgbot.agent.reserve.quorum.api import QuoRefused
from awgbot.agent.reserve.quorum.model import PROBE_APPLY_S
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.core.iface.model import Opt
from tests5.reserve.qprobe._make import (PEER_IP, PORT, SEEN, Rig, codes, host_refused, key, lines, make, peer_st, quo,
                                         watched)


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _with_mine(tmp_path: Path, line: str = "a", away: bool = False) -> Rig:
    rig = make(tmp_path, line=line)
    rig.side.tick()
    assert rig.side.qprobe_in(rig.word())
    rig.away(away)
    return rig


# ── желаемое ─────────────────────────────────────────────────────────────────
def test_nothing_is_wanted_without_own_probe_and_not_away(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    assert dict(rig.side.wanted()) == {}
    rig.unpair()
    assert dict(rig.side.wanted()) == {}


@pytest.mark.parametrize("line", ["a", "b"])
def test_accepted_params_make_the_probe_to_her_responder(tmp_path: Path, line: str) -> None:
    rig = _with_mine(tmp_path, line)
    w = rig.word()
    want = rig.side.wanted()
    name = f"awgq{rig.other}h"
    assert list(want) == [name]
    got = want[name]
    assert (got.name, got.l, got.target, got.port) == (name, rig.other, "h", None)
    p = got.probe
    assert (p.addr, p.priv, p.peer_pub, p.psk, p.allowed, p.endpoint) == (
        w.probe.addr, w.probe.priv, w.probe.peer_pub, w.probe.psk, w.probe.allowed, w.probe.endpoint)
    assert p.opts == (Opt(key="Jc", value="5"),)


def test_port_comes_from_her_state(tmp_path: Path) -> None:
    """Цена ошибки: зонд стучится в порт ответчика по умолчанию, а у второй стороны он иной — «не вижу» навсегда."""
    rig = _with_mine(tmp_path)
    rig.st(peer_st(quorum=quo("b", 8790)))
    assert rig.side.wanted()["awgqbh"].port == 8790


@pytest.mark.parametrize("case", ["no_st", "no_quo", "my_line"])
def test_port_is_unknown_without_her_line_state(tmp_path: Path, case: str) -> None:
    rig = _with_mine(tmp_path)
    rig.st({"no_st": None, "no_quo": peer_st(), "my_line": peer_st(quorum=quo("a", 8790))}[case])
    assert rig.side.wanted()["awgqbh"].port is None


def test_away_adds_the_probe_to_my_clone(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path, away=True)
    want = rig.side.wanted()
    assert sorted(want) == ["awgqar", "awgqbh"]
    clone, node = want["awgqar"], rig.node("a")
    assert (clone.l, clone.target, clone.port) == ("a", "r", None)
    assert (clone.probe.addr, clone.probe.priv, clone.probe.psk) == (node.addr, node.priv, node.psk)
    assert clone.probe.allowed == qaddrs.responder_addr("a", clone=True)
    assert clone.probe.endpoint == f"{PEER_IP}:{PORT}"
    rig.away(False)
    assert sorted(rig.side.wanted()) == ["awgqbh"]


def test_blind_probe_follows_the_address_the_pair_link_sees(tmp_path: Path) -> None:
    """Цена ошибки: вторая сторона сменила адрес — мой «не вижу» складывается с «не вижу» её шлюзов."""
    rig = _with_mine(tmp_path)
    rig.you(SEEN)
    rig.sees(None)
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{PEER_IP}:51820", "без голосующего — как новый"
    rig.sees("see")
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{PEER_IP}:51820"
    rig.sees("uns")
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{SEEN}:51820"


# ── применение ───────────────────────────────────────────────────────────────
def test_first_apply_raises_wanted_and_drops_extra(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path, away=True)
    want = rig.side.wanted()
    rig.up["awgqah"] = None
    rig.up["awgqbh"] = None
    rig.mark()
    assert dict(rig.side.apply()) == dict(want)
    assert rig.hops() == ["quo_state", "quo_down", "quo_up", "quo_up"]
    assert rig.hargs("quo_down") == [{"name": "awgqah"}]
    assert rig.hargs("quo_up") == [{"name": n, "probe": want[n].probe, "port": want[n].port}
                                   for n in ("awgqar", "awgqbh")]


def test_apply_waits_for_its_period(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rig.side.apply()
    rig.mark()
    rig.shift(PROBE_APPLY_S - 1)
    assert list(rig.side.apply()) == ["awgqbh"] and rig.hops() == []
    rig.shift(1)
    rig.side.apply()
    assert rig.hops() == ["quo_state", "quo_up"]


@pytest.mark.parametrize("what", ["word", "addr", "away", "force"])
def test_changed_wanted_or_force_applies_at_once(tmp_path: Path, what: str) -> None:
    rig = _with_mine(tmp_path)
    rig.side.apply()
    rig.mark()
    if what == "word":
        rig.side.qprobe_in(rig.word(priv=key(0xC7)))
    elif what == "addr":
        rig.you(SEEN)
        rig.sees("uns")
    elif what == "away":
        rig.away(True)
    want = rig.side.apply(force=(what == "force"))
    assert rig.hops("quo_up") == ["quo_up"] * len(want)


def test_only_a_new_raise_is_told(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = _with_mine(tmp_path)
    rig.side.apply()
    rig.side.apply(force=True)
    assert rig.hops("quo_up") == ["quo_up", "quo_up"] and codes(caplog).count("probe_up") == 1


def test_unknown_state_drops_nothing_and_still_raises(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """«Не узнать» — не «зондов нет»: по сорвавшемуся чтению лишнее не снимается."""
    rig = _with_mine(tmp_path)
    rig.up["awgqah"] = None
    rig.breaks("host.quo_state", host_refused("timeout"))
    rig.mark()
    rig.side.apply()
    assert rig.hops() == ["quo_state", "quo_up"] and "awgqah" in rig.up
    assert codes(caplog).count("probe_state") == 1


@pytest.mark.parametrize("code", ["link_down", "timeout"])
def test_refused_raise_is_told_with_its_code_and_the_other_goes(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                                code: str) -> None:
    rig = _with_mine(tmp_path, away=True)
    rig.up_fail["awgqar"] = QuoRefused(code, "DUMMY")
    rig.side.apply()
    (line,) = lines(caplog, "probe_up_refused")
    assert "awgqar" in line and code in line
    assert "awgqbh" in rig.up and "awgqar" not in rig.up


def test_unknown_raise_outcome_is_told_apart(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = _with_mine(tmp_path, away=True)
    rig.up_fail["awgqar"] = host_refused()
    rig.side.apply()
    assert codes(caplog).count("probe_up_unknown") == 1 and "probe_up_refused" not in codes(caplog)
    assert "awgqbh" in rig.up


def test_failed_drop_does_not_stop_the_raise(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = _with_mine(tmp_path)
    rig.up["awgqah"] = None
    rig.breaks("host.quo_down")
    rig.side.apply()
    assert codes(caplog).count("probe_down") == 1 and rig.up.get("awgqbh") is not None


def test_failed_apply_repeats_after_the_period(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rig.up_fail["awgqbh"] = QuoRefused("netns")
    rig.side.apply()
    rig.up_fail.clear()
    rig.mark()
    rig.shift(PROBE_APPLY_S - 1)
    rig.side.apply()
    assert rig.hops() == []
    rig.shift(1)
    rig.side.apply()
    assert rig.hops("quo_up") == ["quo_up"] and "awgqbh" in rig.up


@pytest.mark.parametrize("what", ["lead.away", "view"])
def test_unknown_wanted_touches_nothing_and_the_next_apply_goes_at_once(tmp_path: Path,
                                                                        caplog: pytest.LogCaptureFixture,
                                                                        what: str) -> None:
    """Цена ошибки: сбой чтения выглядит как «интерфейсов не надо» — стоящие зонды сняты, свой голос слепнет."""
    rig = _with_mine(tmp_path)
    first = dict(rig.side.apply())
    rig.mark()
    rig.breaks(what)
    with pytest.raises(RuntimeError):
        rig.side.wanted()
    assert dict(rig.side.apply()) == first
    assert rig.hops() == [] and codes(caplog).count("probe_wanted") == 1
    rig.mends(what)
    rig.side.apply()
    assert rig.hops() == ["quo_state", "quo_up"]
    rig.side.apply()
    assert rig.hops() == ["quo_state", "quo_up"], "после довоза срок снова в силе"


@pytest.mark.parametrize("what", ["peers.params", "addrs.peer_ip"])
def test_unknown_clone_params_keep_the_standing_clone_probe(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                            what: str) -> None:
    """Цена ошибки: сбой соседа в отъезде выглядит как «зонд клона не нужен» — он снят, и свой голос о клоне
    слепнет на время сбоя."""
    rig = _with_mine(tmp_path, away=True)
    first = dict(rig.side.apply())
    assert sorted(first) == sorted(rig.up) == ["awgqar", "awgqbh"]
    rig.mark()
    rig.breaks(what)
    with pytest.raises(RuntimeError):
        rig.side.wanted()
    assert rig.side.probe_for("a", "r") is None
    assert dict(rig.side.apply()) == first
    assert dict(rig.side.apply(force=True)) == first
    assert rig.hops() == [] and sorted(rig.up) == ["awgqar", "awgqbh"]
    assert codes(caplog).count("probe_wanted") == 2
    rig.mends(what)
    assert dict(rig.side.apply()) == first
    assert rig.hops() == ["quo_state", "quo_up", "quo_up"], "сосед ответил — применение идёт без ожидания срока"


def test_peer_address_answered_as_absent_drops_the_clone_probe(tmp_path: Path,
                                                               caplog: pytest.LogCaptureFixture) -> None:
    """Сосед ответил, адреса нет — это «зонда нет», а не «не узнать»: интерфейс клона не нужен и снимается."""
    rig = _with_mine(tmp_path, away=True)
    rig.side.apply()
    rig.mark()
    rig.peer_ip(None)
    assert sorted(rig.side.apply()) == ["awgqbh"]
    assert rig.hargs("quo_down") == [{"name": "awgqar"}] and sorted(rig.up) == ["awgqbh"]
    assert "probe_wanted" not in codes(caplog) and "probe_params" not in codes(caplog)


def test_unknown_wanted_before_any_apply_is_empty(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rig.breaks("lead.away")
    assert dict(rig.side.apply()) == {} and rig.hops() == []


def test_apply_without_pair_is_empty_and_calls_nothing(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False)
    rig.up["awgqbh"] = None
    assert dict(rig.side.apply(force=True)) == {} and rig.hops() == []

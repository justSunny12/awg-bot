"""Автомат `quorum_cand`: запасной сигнал по линку — окно аварийного кода, когда кворум линии второй стороны не
решает, а она не на связи: открытие по сроку, передача окна голосам, закрытие."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Off, Tally, Timing
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CandData, CodeWin
from awgbot.agent.wire.quorum.words import QMem
from tests5.reserve.qcand._make import FORM, NOW, WP, Rig, at, fire, inn, make, qt, row, snap, which

UP = Timing().up_s
DOWN: dict[str, Any] = {"active": False, "peer_alive": False, "down_since": NOW}
LINKED = CodeWin(open=True, since=NOW, episode=NOW, by="link", told=True)
FEW = Tally((), ("a1",), ("a2",))
WATCH = qt("code_link_watch")


def shut(rig: Rig) -> list[str]:
    return [e.variant for e in rig.told(w.CODE_SHUT)]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def linked(rig: Rig, **facts: Any) -> Rig:
    """Окно открыто по линку: её кворум не решает, она не на связи весь срок."""
    rig.fact(**{**DOWN, **facts})
    rig.shift(UP)
    assert rig.link() == "T32"
    return rig


# ── открытие ─────────────────────────────────────────────────────────────────
def test_link_opens_after_up_seconds(rig: Rig) -> None:
    rig.fact(**DOWN)
    rig.shift(UP - 1)
    assert rig.link() == "" and not rig.data().code.open
    rig.shift(1)
    assert rig.link() == "T32"
    assert rig.data().code == LINKED and rig.state() == "code" and rig.effects() == []
    mine, theirs = rig.told(w.CODE_NEEDED)
    need = {"peer": "Beta", "me": "Alpha", "since": NOW, "no": 0, "voters": 0, "threshold": 0, "reason": "off",
            "off": "other"}
    assert (mine.variant, mine.fields) == ("at_reserve", {**need, "peer_told": True, "same_admin": False})
    assert (theirs.variant, theirs.fields) == ("at_primary", need)
    assert rig.link() == ""
    short = replace(Timing(), up_s=20)
    assert which(row(), WATCH, snap(now=at(19), timing=short, **DOWN)) == ""
    assert which(row(), WATCH, snap(now=at(20), timing=short, **DOWN)) == "T32"
    assert which(row(), WATCH, snap(now=at(UP), timing=None, **DOWN)) == "T32"  # цифр её лидера нет — свои
    assert which(row(), WATCH, snap(now=at(UP - 1), timing=None, **DOWN)) == ""


@pytest.mark.parametrize("facts, off", [({"off": (Off("no_gateways"), Off("keys"))}, "no_gateways"),
                                        ({"active": True, "off": (Off("release"),)}, "release"),
                                        ({"active": True, "blind": True}, "blind"),
                                        ({"active": False, "blind": True}, "blind"),
                                        ({"active": False}, "other")])
def test_link_off_field(rig: Rig, facts: dict[str, Any], off: str) -> None:
    linked(rig, **facts)
    assert [e.fields["off"] for e in rig.told(w.CODE_NEEDED)] == [off, off]
    assert [e.fields["reason"] for e in rig.told(w.CODE_NEEDED)] == ["off", "off"]


@pytest.mark.parametrize("facts, data", [
    ({"active": True}, None),                                       # кворум её линии в норме
    ({"peer_alive": True}, None),
    ({"blind": True, "gw_sees": True}, None),
    ({"down_since": None}, None),
    ({}, CandData(peer=FORM, code=CodeWin(open=True, since=NOW, episode=NOW, by="quorum"))),
    ({}, CandData(peer=FORM, code=CodeWin(open=False, pending=True))),
    ({"inn": inn("opening")}, None),
    ({"inn": inn("serving")}, None),
    ({"code_block": "not_ready"}, None),
    ({"code_block": "busy"}, None),
    ({"code_block": "no_data", "pkg": False}, None),
])
def test_link_not_opened(facts: dict[str, Any], data: CandData | None) -> None:
    assert which(row(data), WATCH, snap(now=at(UP), **{**DOWN, **facts})) == ""
    assert which(row(), WATCH, snap(now=at(UP), **DOWN)) == "T32"
    assert which(row(), qt(), snap(now=at(UP), **DOWN)) == ""       # шаг сверки окно по линку не ведёт


def test_link_opens_without_code_box(rig: Rig) -> None:
    linked(rig, code_block="no_data", code_box=False, pkg=True)
    assert rig.data().code == LINKED


@pytest.mark.parametrize("block", ["manual_dns", "code_closed"])
def test_link_opens_with_manual_dns(rig: Rig, block: str) -> None:
    linked(rig, code_block=block)
    assert rig.data().code == LINKED


def test_link_opens_when_blind(rig: Rig) -> None:
    linked(rig, active=True, blind=True, gw_sees=False)
    assert rig.data().code == LINKED and rig.told(w.CODE_NEEDED)[0].fields["off"] == "blind"


# ── передача голосам и закрытие ──────────────────────────────────────────────
def test_link_handed_to_quorum(rig: Rig) -> None:
    linked(rig)
    rig.fact(active=True)
    assert rig.link() == "T34"
    assert rig.data().code == replace(LINKED, by="quorum") and len(rig.told(w.CODE_NEEDED)) == 2
    assert rig.link() == "" and shut(rig) == []
    assert rig.tick(None, tally=Tally(("a1",), (), ())) == "W21"    # дальше окно ведут голоса


@pytest.mark.parametrize("own", ["see", "held"])
def test_link_closed_seen(rig: Rig, own: str) -> None:
    linked(rig)
    rig.fact(active=True, own=own)
    rig.shift(4)
    assert rig.link() == "T33s"
    assert rig.data().code == replace(LINKED, open=False, closed="seen", closed_at=at(UP + 4))
    assert shut(rig) == ["seen"] and rig.state() == "quiet"


@pytest.mark.parametrize("facts", [{"own": "sus"}, {"own": "new", "peer_alive": True}])
def test_link_closed_quietly(rig: Rig, facts: dict[str, Any]) -> None:
    linked(rig)
    rig.fact(active=True, **facts)
    assert rig.link() == "T33l"
    assert rig.data().code == replace(LINKED, open=False, closed="link", closed_at=at(UP)) and shut(rig) == []


def test_link_kept_while_view_new_and_down(rig: Rig) -> None:
    linked(rig)
    rig.fact(active=True, own="new")
    assert rig.link() == "" and rig.data().code == LINKED


def test_link_closed_when_back(rig: Rig) -> None:
    linked(rig)
    rig.fact(peer_alive=True)
    assert rig.link() == "T33b"
    assert rig.data().code == replace(LINKED, open=False, closed="link", closed_at=at(UP)) and shut(rig) == ["link"]
    assert rig.told(w.CODE_SHUT)[0].fields == {"peer": "Beta", "me": "Alpha"}


def test_link_closed_when_gateway_sees(rig: Rig) -> None:
    linked(rig, active=True, blind=True)
    assert rig.link() == ""
    rig.fact(gw_sees=True)
    assert rig.link() == "T33b"
    assert rig.data().code.closed == "quorum" and shut(rig) == ["quorum"]
    seen = fire(row(CandData(peer=FORM, code=LINKED), "code"), WATCH, snap(blind=True, gw_sees=True))
    assert [e.variant for e in seen.emits] == ["link"]              # она на связи — причина закрытия по линку


def test_link_ignores_quorum_window(rig: Rig) -> None:
    assert rig.tick(None, tally=FEW) == "W20"
    window = rig.data().code
    for facts in ({"own": "see"}, {"own": "sus"}, {"active": False}, {"active": False, "peer_alive": False}):
        rig.fact(**{"active": True, "own": "uns", "peer_alive": True, **facts})
        assert rig.link() == ""
    assert rig.data().code == window and shut(rig) == []

"""Тест-строки `quorum_lead`: состав линии и его поколения, слово `qmem`, ключи, слепота своего зонда."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from awgbot.agent.quorum.model import Members
from awgbot.agent.reserve.fsm.table import Call, Event, PairSay
from awgbot.agent.reserve.pair.keys.model import Gens, KeysDone, KeysRenew
from awgbot.agent.reserve.quorum.model import LeadData, ProbeSent, QKeysDone, QKeysDrop, QKeysSync
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QMem, QMemOk
from tests5.reserve.qlead._rows import FORM, NOW, at, fire, got, lead, qt, row, said, snap, which

WP = "word:quorum_pair"
WIDER = Members(MembersForm("a", 1, ("a", "b", "a1", "a2", "a3")))
BARE = Members(MembersForm("a", 1, ("a", "b")))
PEER = cast(St, SimpleNamespace(name="beta", inn="serving"))
WAITING = lead(mine=replace(FORM, g=2))                   # поколение 2 предложено, действует 1


# ── состав ───────────────────────────────────────────────────────────────────
def test_t01_first_composition() -> None:
    r = row("off", LeadData())
    assert which(r, qt("refresh"), snap()) == "T01"
    nxt = fire(r, qt("refresh"), snap())
    assert nxt.row.state == "leading" and got(nxt).mine == FORM and got(nxt).active is None
    assert (nxt.role, nxt.effects, nxt.emits) == ("", (), ())


@pytest.mark.parametrize("kw", [{"paired": False}, {"side": None}, {"members": None}])
def test_t01_guards(kw: dict[str, Any]) -> None:
    assert which(row("off", LeadData()), qt("refresh"), snap(**kw)) == ""


def test_t01_other_step_is_not_it() -> None:
    assert which(row("off", LeadData()), qt("qmem"), snap()) == ""


def test_t02_number_above_mine() -> None:
    r = row("leading", lead(mine=replace(FORM, g=4), active=replace(FORM, g=4), qmem_at=at(-5)))
    f = snap(members=WIDER)
    assert which(r, qt("refresh"), f) == "T02"
    d = got(fire(r, qt("refresh"), f))
    assert d.mine == MembersForm("a", 5, WIDER.form.members) and d.qmem_at is None
    assert d.active is not None and d.active.g == 4


def test_t02_same_members_no_rule() -> None:
    assert which(row(), qt("refresh"), snap()) == ""


def test_t02_after_t04b_number_above_named_by_peer() -> None:
    step = fire(row(), Event(WP, QMemOk("a", 7)), snap())
    assert got(step).mine == replace(FORM, g=8)
    nxt = fire(step.row, qt("refresh"), snap(members=WIDER))
    assert got(nxt).mine == MembersForm("a", 9, WIDER.form.members)


def test_t02_replaces_unconfirmed_proposal() -> None:
    f = snap(members=WIDER)
    assert which(row("leading", WAITING), qt("refresh"), f) == "T02"
    d = got(fire(row("leading", WAITING), qt("refresh"), f))
    assert d.mine == MembersForm("a", 3, WIDER.form.members) and d.active == FORM


@pytest.mark.parametrize("kw", [{"out": "away"}, {"out": "handing"}, {"busy": True}, {"fleet": True}])
def test_t02_holds_when_not_settled(kw: dict[str, Any]) -> None:
    assert which(row(), qt("refresh"), snap(members=WIDER, **kw)) == ""


def test_t03_pair_gone_drops_composition() -> None:
    f = snap(paired=False, side=None, members=None, leader=False)
    assert which(row(), qt("refresh"), f) == "T03"
    nxt = fire(row(), qt("refresh"), f)
    d = got(nxt)
    assert nxt.row.state == "off" and (d.mine, d.active, d.acked_at, d.qmem_at) == (None, None, None, None)
    assert nxt.role == ""
    assert which(nxt.row, qt("refresh"), f) == ""


def test_t04a_confirms_proposal() -> None:
    r = row("leading", WAITING)
    assert which(r, Event(WP, QMemOk("a", 2)), snap()) == "T04a"
    d = got(fire(r, Event(WP, QMemOk("a", 2)), snap()))
    assert d.active == d.mine == replace(FORM, g=2) and d.acked_at == NOW


def test_t04a_smaller_and_larger_generation_do_not_activate() -> None:
    r = row("leading", WAITING)
    assert which(r, Event(WP, QMemOk("a", 1)), snap()) == ""
    assert which(r, Event(WP, QMemOk("a", 3)), snap()) == "T04b"
    d = got(fire(r, Event(WP, QMemOk("a", 3)), snap()))
    assert d.active == FORM and d.mine == replace(FORM, g=4) and d.qmem_at is None


def test_t04a_foreign_line_and_repeat() -> None:
    assert which(row("leading", WAITING), Event(WP, QMemOk("b", 2)), snap()) == ""
    assert which(row(), Event(WP, QMemOk("a", 1)), snap()) == ""


@pytest.mark.parametrize("kw", [{"out": "away"}, {"busy": True}, {"fleet": True}])
def test_t04b_holds_when_not_settled(kw: dict[str, Any]) -> None:
    assert which(row(), Event(WP, QMemOk("a", 7)), snap(**kw)) == ""


def test_t04b_takes_members_by_facts() -> None:
    d = got(fire(row(), Event(WP, QMemOk("a", 7)), snap(members=WIDER)))
    assert d.mine == MembersForm("a", 8, WIDER.form.members)


def test_t53_says_qmem_and_repeats_not_sooner() -> None:
    r = row("leading", WAITING)
    assert which(r, qt("qmem"), snap()) == "T53"
    nxt = fire(r, qt("qmem"), snap())
    assert nxt.effects == (PairSay(QMem(l="a", g=2, members=FORM.members)),) and got(nxt).qmem_at == NOW
    assert which(row("leading", replace(WAITING, qmem_at=at(-29))), qt("qmem"), snap()) == ""
    assert which(row("leading", replace(WAITING, qmem_at=at(-30))), qt("qmem"), snap()) == "T53"


def test_t53_guards() -> None:
    assert which(row(), qt("qmem"), snap()) == ""                              # предложение подтверждено
    assert which(row("leading", WAITING), qt("qmem"), snap(peer_alive=False)) == ""


# ── ключи ────────────────────────────────────────────────────────────────────
def test_t05c_code_box_missing_calls_renew() -> None:
    f = snap(code_box=False)
    assert which(row(), qt("keys_ensure"), f) == "T05c"
    nxt = fire(row(), qt("keys_ensure"), f)
    assert nxt.effects == (Call(KeysRenew(why="restored", code=True)),) and nxt.row == row()
    assert which(row(), qt("keys_ensure"), snap()) == ""
    assert which(row(), qt("keys_ensure"), snap(code_box=False, paired=False)) == ""


def test_t05r_outcome_says_code_changed() -> None:
    done = Event("effect:keys", KeysDone("renew", True, Gens(2, 2, "ab" * 8, 2)))
    assert which(row(), done, snap()) == "T05r"
    nxt = fire(row(), done, snap(peer_st=PEER))
    assert said(nxt) == [("evt_reservePair_code_changed", "restored")] and nxt.emits[0].fields == {"peer": "beta"}
    assert fire(row(), done, snap()).emits[0].fields == {}
    assert which(row(), Event("effect:keys", KeysDone("renew", False, Gens(1, 1, "ab" * 8, 1))), snap()) == ""


def test_t06_keys_confirmed_once() -> None:
    r = row("leading", lead(keys_ok=False))
    assert which(r, qt("wanted"), snap()) == "T06"
    assert got(fire(r, qt("wanted"), snap())).keys_ok is True
    assert which(row(), qt("wanted"), snap()) == ""
    assert which(r, qt("wanted"), snap(keys_confirmed=False)) == ""


def test_t07_extra_polynomial_dropped() -> None:
    f = snap(members=BARE, qkeys_fit=False)
    assert which(row(), qt("keys_sync"), f) == "T07"
    assert fire(row(), qt("keys_sync"), f).effects == (Call(QKeysDrop()),)
    assert which(row(), qt("keys_sync"), snap(members=BARE)) == ""
    assert which(row(), qt("keys_sync"), snap(members=None, qkeys_fit=False)) == ""


def test_t07r_drop_outcome_clears_confirmation() -> None:
    done = Event("effect:qkeys", QKeysDone("drop", True))
    assert which(row(), done, snap()) == "T07r"
    assert got(fire(row(), done, snap())).keys_ok is False
    assert which(row(), Event("effect:qkeys", QKeysDone("drop", False)), snap()) == ""
    assert which(row("leading", lead(keys_ok=False)), done, snap()) == ""


def test_t08_polynomial_for_threshold() -> None:
    f = snap(qkeys_fit=False)
    assert which(row(), qt("keys_sync"), f) == "T08"
    assert fire(row(), qt("keys_sync"), f).effects == (Call(QKeysSync(t=2, xs=(1, 2, 3))),)
    assert which(row(), qt("keys_sync"), snap()) == ""
    assert which(row(), qt("keys_sync"), snap(qkeys_fit=False, paired=False)) == ""


def test_t08r_sync_outcome_says_enabled_once() -> None:
    done = Event("effect:qkeys", QKeysDone("sync", True, 3, "cd" * 8, first=True))
    r = row("leading", lead(keys_ok=False))
    assert which(r, done, snap()) == "T08r"
    nxt = fire(r, done, snap(peer_st=PEER, gw_names=((1, "Север"),)))
    assert said(nxt) == [("evt_reserveQuorum_enabled", "")]
    # ссылки на слоты по каталогу событий; имени слота в фактах нет — имя узла
    assert nxt.emits[0].fields == {"peer": "beta", "me": "alpha",
                                   "gateways": [{"id": 1, "name": "Север"}, {"id": 2, "name": "a2"}]}
    assert which(row(), done, snap()) == "T08r"
    assert which(r, done, snap(paired=False, members=None)) == ""                                # пара распалась
    assert which(r, Event("effect:qkeys", QKeysDone("sync", True, 4, "ef" * 8)), snap()) == ""   # смена порога
    assert which(r, Event("effect:qkeys", QKeysDone("sync", False, first=True)), snap()) == ""


# ── слепота своего зонда ─────────────────────────────────────────────────────
def test_probe_blindness_marked_and_cleared() -> None:
    blind = Event("tick:quorum_probe", ProbeSent(False))
    sees = Event("tick:quorum_probe", ProbeSent(True))
    assert which(row(), blind, snap()) == "N01"
    marked = fire(row(), blind, snap())
    assert got(marked).blind_since == NOW
    assert which(marked.row, blind, snap()) == ""
    assert which(marked.row, blind, snap(now=at(59))) == ""
    assert which(marked.row, blind, snap(now=at(60))) == "N03"                   # предел: max(up_s, два повтора сокета)
    long = fire(marked.row, blind, snap(now=at(60)))
    assert (got(long).blind_since, got(long).blind_told) == (NOW, True)
    assert which(long.row, blind, snap(now=at(600))) == ""
    cleared = fire(long.row, sees, snap())
    assert (got(cleared).blind_since, got(cleared).blind_told) == (None, False)
    assert which(marked.row, sees, snap()) == "N02"
    assert got(fire(marked.row, sees, snap())).blind_since is None
    assert which(row(), sees, snap()) == ""

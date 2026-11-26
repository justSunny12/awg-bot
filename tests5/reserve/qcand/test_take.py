"""Автомат `quorum_cand`: решение «забираю» — запись, повторы круга, ответы шлюзов, просьба лидеру, снятие решения,
исход приёма, причина запрета автоматического переезда и эпизод «запись вручную». Отказ лидера и сроки просьбы —
`test_take_ask.py`."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Confirm, Rel, Take, Tally
from awgbot.agent.reserve.fsm.table import Event, GwSay, PairSay
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.quorum.cand_model import Manual, TakeReply, Took
from awgbot.agent.wire.pair.words import Ask
from awgbot.agent.wire.quorum.words import QMem, QRel
from tests5.reserve.qcand._make import (BLOCKED, FORM, NODES, NOW, WP, Rig, asking, at, ct, fire, got, inn, make, qt,
                                        row, snap, taken, which)

OK, NO = "gw:qtake_ok", "gw:qtake_no"
SEEN = Tally(("a1",), (), ("a2",))


def qrel(*slots: int, e: int = 4) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "e": e} for s in slots]


def clean(d: Any) -> bool:
    """Решения в данных нет — ни одной его отметки."""
    return ((d.taking, d.took, d.stage_at, d.need_at, d.agreed_at, d.no_since, d.asked, d.own_uns)
            == (None, None, None, None, None, None, False, False))


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


# ── запись решения ───────────────────────────────────────────────────────────
def test_confirm_writes_decision(rig: Rig) -> None:
    rig.shift(100)
    assert rig.tick(Confirm(NODES, n=7), no_since=NOW, confirming=True) == "T06"
    d = rig.data()
    assert d.taking == Taking(e=4, nodes=NODES, stage="confirm", paused=False, busy=0, ok=(), n=7)
    assert d.took == Took(l="a", e=4, nodes=NODES)
    assert (d.stage_at, d.no_since, d.own_uns, d.asked, d.agreed_at, d.need_at) == (at(100), NOW, True, False, None,
                                                                                   None)
    assert d.peer == FORM and rig.state() == "quiet"
    assert rig.effects() == [] and rig.events.kinds() == []
    nxt = fire(row(), ct(Confirm(NODES, n=7), no_since=None), snap(now=at(3)))
    assert (nxt.effects, nxt.emits, nxt.sends, nxt.role) == ((), (), (), "")
    assert got(nxt).no_since == at(3)                               # начала большинства машина не назвала


def test_confirm_rf_when_own_sees(rig: Rig) -> None:
    rig.fact(own="see")
    rig.decided()
    assert rig.data().own_uns is False


def test_confirm_clears_auto_block(rig: Rig) -> None:
    rig.fact(block="busy")
    assert rig.tick(Confirm(NODES, n=1)) == "T07" and rig.data().auto_block == "busy"
    rig.fact(block=None)
    assert rig.tick(Confirm(NODES, n=2)) == "T06"
    assert rig.data().auto_block is None and rig.data().taking is not None


@pytest.mark.parametrize("block", ["busy", "damper", "interval", "not_ready"])
def test_confirm_blocked_no_decision(rig: Rig, block: str) -> None:
    rig.fact(block=block, own="see" if block in ("damper", "interval") else "uns")
    assert rig.tick(Confirm(NODES, n=1)) == "T07"
    d = rig.data()
    assert clean(d) and d.auto_block == block and d.manual is None
    assert rig.effects() == [] and rig.events.kinds() == []


def test_confirm_without_own_voter_no_decision(rig: Rig) -> None:
    rig.fact(own_e=None)
    assert rig.tick(Confirm(NODES, n=1)) == ""
    assert clean(rig.data())
    assert which(row(), ct(Confirm(NODES, n=1)), snap(side=None)) == ""


def test_confirm_while_in_not_idle_no_decision(rig: Rig) -> None:
    rig.fact(inn=inn("opening"))
    assert rig.tick(Confirm(NODES, n=1)) == ""
    assert clean(rig.data())


def test_confirm_blocked_same_reason_no_transition(rig: Rig) -> None:
    rig.fact(block="busy")
    assert rig.tick(Confirm(NODES, n=1)) == "T07"
    assert rig.tick(Confirm(NODES, n=2)) == ""
    rig.fact(block="not_ready")
    assert rig.tick(Confirm(NODES, n=3)) == "T07" and rig.data().auto_block == "not_ready"


# ── запись вручную ───────────────────────────────────────────────────────────
def test_confirm_manual_dns_tells_once(rig: Rig) -> None:
    rig.fact(block="manual_dns")
    rig.shift(60)
    assert rig.tick(Confirm(NODES, n=1), no_since=NOW, tally=Tally(("a3",), NODES, ())) == "T07m"
    (said,) = rig.told(BLOCKED)
    assert said.variant == "manual_dns"
    assert said.fields == {"peer": "Beta", "me": "Alpha", "since": NOW, "no": 2, "voters": 3, "linked": True}
    d = rig.data()
    assert d.manual == Manual(told=True, since=NOW) and d.auto_block == "manual_dns" and clean(d)
    assert rig.tick(Confirm(NODES, n=2)) == ""
    assert len(rig.told(BLOCKED)) == 1 and rig.effects() == []
    nxt = fire(row(), ct(Confirm(NODES, n=1), no_since=None, tally=Tally((), (), NODES)),
               snap(now=at(9), block="manual_dns", session_up=False))
    assert nxt.effects == () and len(nxt.emits) == 1
    assert nxt.emits[0].fields == {"peer": "Beta", "me": "Alpha", "since": at(9), "no": 0, "voters": 3,
                                   "linked": False}
    assert got(nxt).manual == Manual(told=True, since=at(9))


def test_manual_event_me_falls_back_to_line(rig: Rig) -> None:
    rig.fact(block="manual_dns", me="")
    assert rig.tick(Confirm(NODES, n=1)) == "T07m"
    assert rig.told(BLOCKED)[0].fields["me"] == "b"
    nxt = fire(row(), ct(Confirm(("b1",), n=1)), snap(block="manual_dns", me="", side="b"))
    assert nxt.emits[0].fields["me"] == "a"


def test_manual_cleared_when_seen(rig: Rig) -> None:
    rig.fact(block="manual_dns")
    rig.tick(Confirm(NODES, n=1))
    assert rig.tick(None, tally=SEEN, no_since=None) == "T11"
    assert rig.data().manual is None and rig.data().auto_block == "manual_dns"
    assert rig.tick(Confirm(NODES, n=2)) == "T07m" and len(rig.told(BLOCKED)) == 2       # новый эпизод


def test_manual_kept_while_majority_no(rig: Rig) -> None:
    rig.fact(block="manual_dns")
    rig.tick(Confirm(NODES, n=1))
    assert rig.tick(None, tally=Tally(("a1",), ("a2", "a3"), ()), no_since=NOW) == ""
    assert rig.data().manual is not None


def test_manual_kept_when_nobody_sees(rig: Rig) -> None:
    rig.fact(block="manual_dns")
    rig.tick(Confirm(NODES, n=1))
    assert rig.tick(None, tally=Tally((), (), NODES), no_since=None) == "W20"   # не `T11`: окно кода — своё правило
    assert rig.data().manual is not None


# ── повтор круга и ответы шлюзов ─────────────────────────────────────────────
def test_confirm_repeat_updates_round_and_nodes(rig: Rig) -> None:
    rig.decided()
    rig.fact(own_e=9)
    assert rig.tick(Confirm(("a2", "a3"), n=8), confirming=True) == "T06r"
    d = rig.data()
    assert d.taking == Taking(e=4, nodes=("a1", "a2", "a3"), stage="confirm", paused=False, busy=0, ok=(), n=8)
    assert d.took == Took(l="a", e=4, nodes=("a1", "a2", "a3"))
    assert rig.effects() == []


def test_confirm_in_ask_stage_no_transition(rig: Rig) -> None:
    asking(rig)
    assert rig.tick(Confirm(NODES, n=8)) == ""
    assert which(row(taken("points")), ct(Confirm(NODES, n=8)), snap()) == ""
    assert which(row(taken("opened")), ct(Confirm(NODES, n=8)), snap()) == ""


def test_take_ok_recorded(rig: Rig) -> None:
    rig.decided()
    assert rig.send(OK, TakeReply("a1", 4, 7)) == "G01"
    assert rig.data().taking.ok == ("a1",) and rig.effects() == []
    assert rig.send(OK, TakeReply("a2", 4, 6)) == "G01"             # номер круга сверяет машина, не правило
    assert rig.data().taking.ok == NODES


def test_take_ok_twice_once(rig: Rig) -> None:
    rig.decided()
    rig.send(OK, TakeReply("a1", 4, 7))
    assert rig.send(OK, TakeReply("a1", 4, 7)) == ""
    assert rig.data().taking.ok == ("a1",)


def test_take_ok_other_epoch_ignored(rig: Rig) -> None:
    rig.decided()
    assert rig.send(OK, TakeReply("a1", 5, 7)) == "" and rig.send(OK, TakeReply("a1", 3, 7)) == ""
    assert rig.data().taking.ok == ()


def test_take_ok_foreign_node_ignored(rig: Rig) -> None:
    rig.decided()
    assert rig.send(OK, TakeReply("a9", 4, 7)) == ""
    assert rig.data().taking.ok == ()


def test_take_ok_without_decision_ignored(rig: Rig) -> None:
    assert rig.send(OK, TakeReply("a1", 4, 7)) == "" and rig.send(NO, TakeReply("a1", 4, 7, "seen")) == ""
    asking(rig)
    assert rig.send(OK, TakeReply("a1", 4, 7)) == "" and rig.send(NO, TakeReply("a1", 4, 7, "seen")) == ""


def test_take_no_removes_confirmed(rig: Rig) -> None:
    rig.decided()
    rig.send(OK, TakeReply("a1", 4, 7))
    rig.send(OK, TakeReply("a2", 4, 7))
    assert rig.send(NO, TakeReply("a1", 4, 7, "seen")) == "G02"
    assert rig.data().taking.ok == ("a2",)
    assert rig.send(NO, TakeReply("a1", 4, 7, "seen")) == ""        # уже не среди подтвердивших
    assert rig.send(NO, TakeReply("a2", 5, 7, "epoch")) == ""       # отказ под другую эпоху


def test_take_no_keeps_nodes_for_release(rig: Rig) -> None:
    rig.decided()
    rig.send(OK, TakeReply("a1", 4, 7))
    rig.send(NO, TakeReply("a1", 4, 7, "lapsed"))
    assert rig.data().taking.nodes == NODES and rig.data().took.nodes == NODES
    assert rig.tick(Rel(())) == "T12"
    assert rig.said("QRel") == qrel(1, 2)


# ── подтверждений хватило ────────────────────────────────────────────────────
def test_take_step_asks_alive_leader(rig: Rig) -> None:
    rig.decided()
    rig.shift(8)
    assert rig.tick(Take(("a2", "a1")), decided=True) == "T06t"
    d = rig.data()
    assert (d.taking.stage, d.taking.ok, d.asked, d.stage_at, d.no_since) == ("ask", ("a2", "a1"), True, at(8), NOW)
    assert rig.said("Ask") == [{"once": True, "since": NOW, "kind": "dead"}] and len(rig.effects()) == 1
    nxt = fire(row(taken(no_since=at(2))), ct(Take(NODES)), snap(now=at(8)))
    assert nxt.effects == (PairSay(Ask(since=at(2), kind="dead"), once=True),) and nxt.emits == ()


def test_take_step_kind_rf(rig: Rig) -> None:
    rig.fact(own="see")
    rig.decided()
    rig.fact(own="uns")                                             # вид переезда — по взгляду на момент решения
    assert rig.tick(Take(NODES)) == "T06t"
    assert rig.said("Ask") == [{"once": True, "since": NOW, "kind": "rf"}]


def test_take_step_dead_link_goes_points(rig: Rig) -> None:
    rig.decided()
    rig.fact(peer_alive=False)
    rig.shift(8)
    assert rig.tick(Take(NODES)) == "T06t"
    d = rig.data()
    assert (d.taking.stage, d.taking.ok, d.asked, d.stage_at) == ("points", NODES, False, at(8))
    assert rig.effects() == []


def test_take_step_without_decision_no_transition(rig: Rig) -> None:
    assert rig.tick(Take(NODES)) == ""
    asking(rig)
    assert rig.tick(Take(NODES)) == ""                              # второй раз — стадия уже не подтверждение


# ── снятие решения ───────────────────────────────────────────────────────────
def test_rel_releases_took_and_step_nodes(rig: Rig) -> None:
    rig.send(WP, QMem("a", 2, FORM.members))
    asking(rig)
    assert rig.tick(Rel(("a3", "a1"))) == "T12"
    assert rig.said("QRel") == qrel(1, 2, 3)
    d = rig.data()
    assert clean(d) and (d.peer, d.peer_next) == (FORM, replace(FORM, g=2)) and rig.state() == "quiet"
    nxt = fire(row(taken("ask", e=6, asked=True, agreed_at=NOW, need_at=NOW, line_e=3)), ct(Rel(("a3",))), snap())
    word = QRel(l="a", e=6)
    assert nxt.effects == (GwSay(1, word, mine=False, once=True), GwSay(2, word, mine=False, once=True), GwSay(3, word, mine=False, once=True))
    assert nxt.emits == () and clean(got(nxt)) and (got(nxt).peer, got(nxt).line_e) == (FORM, 3)


def test_rel_without_decision_no_transition(rig: Rig) -> None:
    assert rig.tick(Rel(NODES)) == ""
    assert rig.effects() == []


def test_release_skips_server_node(rig: Rig) -> None:
    assert rig.tick(Confirm(("a", "a1"), n=1)) == "T06"
    assert rig.tick(Rel(("b",))) == "T12"
    assert rig.said("QRel") == qrel(1)


def test_settle_drops_decision_machine_lost(rig: Rig) -> None:
    rig.decided()
    assert rig.tick(None, confirming=False, decided=False) == "T12r"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2)


def test_settle_keeps_while_confirming(rig: Rig) -> None:
    rig.decided()
    assert rig.tick(None, confirming=True) == ""
    assert rig.data().taking is not None and rig.effects() == []


def test_settle_keeps_while_decided(rig: Rig) -> None:
    asking(rig)
    assert rig.tick(None, decided=True) == ""
    assert rig.data().taking.stage == "ask"


@pytest.mark.parametrize("own", ["see", "held"])
def test_settle_drops_when_own_view_back(rig: Rig, own: str) -> None:
    rig.decided()
    rig.fact(own=own)
    assert rig.tick(None, confirming=True) == "T12o"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2)


def test_settle_keeps_rf_decision_when_own_sees(rig: Rig) -> None:
    rig.fact(own="see")
    rig.decided()
    assert rig.tick(None, confirming=True) == ""
    assert rig.data().taking is not None


def test_settle_keeps_on_sus(rig: Rig) -> None:
    rig.decided()
    for own in ("sus", "new", "uns"):
        rig.fact(own=own)
        assert rig.tick(None, confirming=True) == ""
    assert rig.data().taking is not None


def test_refresh_no_machine_releases(rig: Rig) -> None:
    rig.decided()
    assert rig.refresh() == ""
    rig.fact(exists=False)
    assert rig.refresh() == "T04"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2)
    assert rig.refresh() == ""


# ── решение держится ─────────────────────────────────────────────────────────
def test_rel_kept_while_in_opening(rig: Rig) -> None:
    rig.decided()
    rig.fact(inn=inn("opening"))
    assert rig.tick(Rel(NODES)) == ""
    assert rig.data().taking is not None and rig.effects() == []


def test_rel_kept_when_opened() -> None:
    assert which(row(taken("opened")), ct(Rel(NODES)), snap()) == ""
    assert which(row(taken("opened")), ct(None), snap(own="see")) == ""
    assert which(row(taken("opened")), qt(), snap(exists=False)) == "P18"      # не `T04`: строка выше не подошла
    assert which(row(taken("points")), ct(Rel(NODES)), snap()) == "T12"


def test_settle_kept_while_in_opening(rig: Rig) -> None:
    rig.decided()
    rig.fact(inn=inn("opening"), own="see")
    assert rig.tick(None) == ""
    assert rig.data().taking is not None


def test_no_machine_kept_while_in_opening(rig: Rig) -> None:
    rig.decided()
    rig.fact(inn=inn("opening"), exists=False)
    assert rig.refresh() == ""
    assert rig.data().taking is not None


def test_ask_timeout_waits_while_in_opening(rig: Rig) -> None:
    asking(rig)
    rig.fact(inn=inn("opening"), peer_leaving=True)
    rig.shift(600)
    assert rig.refresh() == ""
    assert rig.data().taking.stage == "ask" and rig.data().agreed_at is None


# ── исход приёма ─────────────────────────────────────────────────────────────
def test_serving_clears_without_release(rig: Rig) -> None:
    rig.fact(block="manual_dns")
    rig.tick(Confirm(NODES, n=1))
    rig.fact(block=None)
    asking(rig)
    assert rig.data().manual is not None
    rig.fact(inn=inn("serving", epoch=5))
    assert rig.send("in:serving") == "I01"
    d = rig.data()
    assert clean(d) and (d.manual, d.auto_block, d.peer) == (None, None, FORM)
    assert rig.said("QRel") == [] and len(rig.effects()) == 1
    nxt = fire(row(taken("opened", auto_block="busy", manual=Manual(True, NOW))), Event("in:serving"), snap())
    assert nxt.effects == () and clean(got(nxt)) and (got(nxt).auto_block, got(nxt).manual) == (None, None)
    only_took = replace(taken(), taking=None)
    assert which(row(only_took), Event("in:serving"), snap()) == "I01"


@pytest.mark.parametrize("stage", ["confirm", "ask", "opened"])
@pytest.mark.parametrize("kind, rule", [("in:failed", "I02f"), ("in:idle", "I02i")])
def test_in_failed_releases(stage: str, kind: str, rule: str) -> None:
    word = QRel(l="a", e=4)
    for state in ("idle", "opening", "serving"):
        r, f = row(taken(stage, auto_block="busy")), snap(inn=inn(state))
        assert which(r, Event(kind), f) == rule
        nxt = fire(r, Event(kind), f)
        assert nxt.effects == (GwSay(1, word, mine=False, once=True), GwSay(2, word, mine=False, once=True))
        assert clean(got(nxt)) and got(nxt).auto_block == "busy"


@pytest.mark.parametrize("stage", ["confirm", "ask"])
def test_in_idle_releases(rig: Rig, stage: str) -> None:
    asking(rig) if stage == "ask" else rig.decided()
    rig.fact(inn=inn("opening"))
    assert rig.send("in:idle") == "I02i"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2)
    rig.fact(inn=inn("idle"))
    rig.decided()
    assert rig.send("in:failed") == "I02f"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2, 1, 2)


def test_in_idle_without_decision_no_transition(rig: Rig) -> None:
    assert [rig.send(k) for k in ("in:idle", "in:failed", "in:serving")] == ["", "", ""]
    assert rig.rules() == ["T01"]


@pytest.mark.parametrize("state", ["serving", "releasing"])
def test_refresh_hosting_clears_without_release(rig: Rig, state: str) -> None:
    rig.decided()
    rig.fact(inn=inn(state), exists=False)
    assert rig.refresh() == "T35"
    assert clean(rig.data()) and rig.effects() == []
    assert rig.refresh() == ""


# ── причина запрета ──────────────────────────────────────────────────────────
def test_auto_block_follows_fact(rig: Rig) -> None:
    rig.fact(block="busy")
    rig.tick(Confirm(NODES, n=1))
    assert rig.refresh() == ""
    rig.fact(block="damper")
    assert rig.refresh() == "T09" and rig.data().auto_block == "damper"
    rig.fact(block=None)
    assert rig.refresh() == "T09" and rig.data().auto_block is None
    assert rig.refresh() == ""


def test_auto_block_kept_during_decision() -> None:
    assert which(row(taken(auto_block="busy")), qt(), snap(block=None)) == ""
    assert which(row(replace(taken(auto_block="busy"), taking=None, took=None)), qt(), snap(block=None)) == "T09"


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_restart_keeps_decision_row(rig: Rig) -> None:
    rig.decided()
    before = rig.data()
    rig.restart()
    assert rig.data() == before and rig.state() == "quiet" and rig.effects() == []
    rig.fact(exists=False)
    assert rig.refresh() == "T04"
    assert clean(rig.data()) and rig.said("QRel") == qrel(1, 2)


def test_release_effects_survive_restart(rig: Rig) -> None:
    rig.decided()
    assert rig.tick(Rel(())) == "T12"
    queued = rig.effects()
    assert len(queued) == 2
    rig.restart()
    assert rig.effects() == queued and rig.said("QRel") == qrel(1, 2)

"""Автомат `quorum_cand`: состав линии второй стороны (предложенный и действующий), отметка эпохи её линии, пары нет."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum import cand_moves
from awgbot.agent.reserve.quorum.cand_model import CandData, CandTie, CodeWin, Took
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QMem, QState
from tests5.reserve.qcand._make import FORM, NODES, NOW, WP, Rig, fire, got, inn, make, qt, row, snap, which

WIDER = MembersForm("a", 2, ("a", "b", "a1", "a2", "a3"))


def word(form: MembersForm = FORM) -> QMem:
    return QMem(form.l, form.g, form.members)       # type: ignore[arg-type]


def follows(e: int, l: str = "a", holder: str = "peer") -> QState:
    return QState(l, e, holder, "follower")         # type: ignore[arg-type]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make(tmp_path)


# ── её состав ────────────────────────────────────────────────────────────────
def test_qmem_first_goes_to_next(rig: Rig) -> None:
    assert rig.send(WP, word()) == "T01"
    assert (rig.data().peer, rig.data().peer_next) == (None, FORM)
    assert rig.effects() == [] and rig.events.kinds() == []
    nxt = fire(row(state="off"), Event(WP, word()), snap())
    assert (nxt.effects, nxt.emits, nxt.sends, nxt.role) == ((), (), (), "")
    assert got(nxt) == CandData(peer_next=FORM)


def test_qmem_with_st_generation_goes_active(rig: Rig) -> None:
    rig.fact(st_g=1)
    assert rig.send(WP, word()) == "T01"
    assert (rig.data().peer, rig.data().peer_next) == (FORM, None)


def test_qmem_same_form_no_transition(rig: Rig) -> None:
    assert rig.send(WP, word()) == "T01"
    assert rig.send(WP, word()) == ""
    assert rig.rules() == ["T01"] and rig.data().peer_next == FORM


def test_qmem_older_generation_ignored(rig: Rig) -> None:
    rig.fact(st_g=2)
    assert rig.send(WP, word(WIDER)) == "T01"
    assert rig.send(WP, word(FORM)) == ""                       # поколение ниже действующего
    assert rig.send(WP, word(replace(WIDER, members=FORM.members))) == ""    # то же поколение другим составом
    assert rig.data().peer == WIDER and rig.data().peer_next is None


def test_qmem_below_pending_ignored(rig: Rig) -> None:
    third = replace(WIDER, g=3)
    assert rig.send(WP, word(third)) == "T01"
    assert rig.send(WP, word(WIDER)) == ""
    assert rig.data().peer_next == third
    # предложение того же поколения другим составом и поколения выше — заменяют ждущее
    same = replace(third, members=FORM.members)
    assert rig.send(WP, word(same)) == "T01" and rig.data().peer_next == same
    assert rig.send(WP, word(replace(third, g=4))) == "T01" and rig.data().peer_next == replace(third, g=4)
    assert rig.data().peer is None


def test_qmem_own_line_ignored(rig: Rig) -> None:
    assert rig.send(WP, word(MembersForm("b", 1, ("a", "b", "b1")))) == ""
    assert rig.data() == CandData()


def test_qmem_bad_form_ignored(rig: Rig) -> None:
    assert rig.send(WP, QMem("a", 1, ("a", "a1", "a2"))) == ""          # второго сервера в составе нет
    assert rig.send(WP, QMem("a", 1, ("a", "b", "b1"))) == ""           # шлюз чужой стороны
    assert rig.send(WP, QMem("a", 0, FORM.members)) == ""               # поколения нет
    assert rig.data() == CandData() and rig.rules() == []


def test_qmem_unpaired_ignored(rig: Rig) -> None:
    rig.fact(paired=False)
    assert rig.send(WP, word()) == ""
    assert which(row(), Event(WP, word()), snap(side=None)) == ""


def test_next_promoted_by_st_generation(rig: Rig) -> None:
    rig.send(WP, word())
    assert rig.refresh() == ""
    rig.fact(st_g=1)
    assert rig.refresh() == "T01a"
    assert (rig.data().peer, rig.data().peer_next) == (FORM, None)
    assert rig.refresh() == "" and rig.effects() == []


def test_next_kept_while_st_older(rig: Rig) -> None:
    rig.fact(st_g=1)
    rig.send(WP, word())
    assert rig.send(WP, word(WIDER)) == "T01"
    assert rig.refresh() == ""
    assert (rig.data().peer, rig.data().peer_next) == (FORM, WIDER)
    rig.fact(paired=True, st_g=3)                                # её `st` ушло дальше предложенного — тоже действует
    assert rig.refresh() == "T01a" and rig.data().peer == WIDER


# ── отметка эпохи её линии ───────────────────────────────────────────────────
def test_qstate_writes_mark_above_word(rig: Rig) -> None:
    assert rig.send(WP, follows(6)) == "Q01"
    assert rig.data().line_e == 7 and rig.effects() == [] and rig.events.kinds() == []
    nxt = fire(row(), Event(WP, follows(6)), snap())
    assert (nxt.effects, nxt.emits, nxt.sends, nxt.role) == ((), (), (), "")
    assert got(nxt) == CandData(line_e=7)


def test_qstate_mark_above_in_epoch(rig: Rig) -> None:
    rig.fact(inn=inn(epoch=9))
    assert rig.send(WP, follows(3)) == "Q01"
    assert rig.data().line_e == 10


def test_qstate_mark_never_lowers(rig: Rig) -> None:
    rig.send(WP, follows(6))
    assert rig.send(WP, follows(2)) == "Q01"
    assert rig.data().line_e == 7


def test_qstate_same_epoch_fires_again(rig: Rig) -> None:
    assert rig.send(WP, follows(6)) == "Q01"
    assert rig.send(WP, follows(6)) == "Q01"
    assert rig.rules() == ["Q01", "Q01"] and rig.data().line_e == 7


def test_qstate_holder_self_ignored(rig: Rig) -> None:
    assert rig.send(WP, follows(6, holder="self")) == ""
    assert rig.data().line_e == 0


def test_qstate_own_line_ignored(rig: Rig) -> None:
    assert rig.send(WP, follows(6, l="b")) == ""
    rig.fact(paired=False)
    assert rig.send(WP, follows(6)) == ""
    assert rig.data().line_e == 0


def test_qstate_with_decision_ignored(rig: Rig) -> None:
    rig.decided()
    assert rig.send(WP, follows(6)) == ""
    assert rig.data().line_e == 0


def test_qstate_with_took_ignored() -> None:
    ev = Event(WP, follows(6))
    assert which(row(CandData(took=Took("a", 4, NODES))), ev, snap()) == ""
    assert which(row(CandData()), ev, snap()) == "Q01"


@pytest.mark.parametrize("state", ["opening", "serving", "relaying"])
def test_qstate_while_hosting_ignored(rig: Rig, state: str) -> None:
    rig.fact(inn=inn(state))
    assert rig.send(WP, follows(6)) == ""
    assert rig.data().line_e == 0


# ── пары нет ─────────────────────────────────────────────────────────────────
def test_unpair_clears_row(rig: Rig) -> None:
    rig.send(WP, word())
    rig.send(WP, follows(6))
    rig.decided()
    assert rig.state() == "quiet"
    assert rig.send("unpair") == "T50"
    assert rig.data() == CandData() and rig.state() == "off"
    assert rig.effects() == [] and rig.events.kinds() == []
    assert rig.send("unpair") == "T50"                              # всегда: пустую строку тоже


def test_unpair_in_caller_tx_rollback_keeps_row(rig: Rig) -> None:
    rig.send(WP, word())
    rig.decided()
    before = rig.data()

    class Boom(Exception):
        pass

    with pytest.raises(Boom):
        with rig.kernel.tx(immediate=True) as cur:
            rig.engine.clear_pair(cur)
            raise Boom
    assert rig.data() == before and rig.state() == "quiet" and "T50" not in rig.rules()
    with rig.kernel.tx(immediate=True) as cur:
        rig.engine.clear_pair(cur)
    assert rig.data() == CandData() and rig.state() == "off" and rig.rules()[-1] == "T50"


def test_refresh_unpaired_clears(rig: Rig) -> None:
    rig.send(WP, word())
    rig.decided()
    rig.fact(paired=False)
    assert rig.refresh() == "T02"
    assert rig.data() == CandData() and rig.state() == "off" and rig.effects() == []


def test_refresh_unpaired_empty_no_transition(rig: Rig) -> None:
    rig.fact(paired=False)
    assert rig.refresh() == ""
    assert rig.rules() == []


def test_state_follows_data(rig: Rig) -> None:
    assert rig.state() == "off"
    rig.send(WP, word())
    assert rig.state() == "quiet"
    rig.fact(st_g=1)
    rig.refresh()
    assert rig.state() == "quiet"
    # прочие состояния — по данным, которые пишут следующие правила: окно кода важнее ничьей, несказанная ничья не в счёт
    r = row(state="off")
    tie = CandTie(since=NOW, told=True)
    assert cand_moves.to(r, CandData(tie=tie)).state == "tie"
    assert cand_moves.to(r, CandData(tie=replace(tie, told=False))).state == "off"
    assert cand_moves.to(r, CandData(peer=FORM, tie=replace(tie, told=False))).state == "quiet"
    assert cand_moves.to(r, CandData(peer=FORM, tie=tie, code=CodeWin(open=True))).state == "code"
    assert cand_moves.to(replace(r, state="code"), CandData()).state == "off"
    assert which(row(state="code"), qt(), snap()) == ""

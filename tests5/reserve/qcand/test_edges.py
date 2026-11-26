"""Автомат `quorum_cand`: края охран — решение есть, а правило не для него; взгляды кроме «вижу» и «не вижу»;
сроки просьбы вне стадии просьбы; причина запрета без решения и без подтверждения машины."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.quorum.model import Confirm, Rel, Take, Tally, Tie
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.quorum import cand_moves
from awgbot.agent.reserve.quorum.cand_model import CandData, Manual
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QMem, QState
from tests5.reserve.qcand._make import FORM, NODES, NOW, WP, at, ct, fire, got, inn, qt, row, snap, taken, which

SEEN = Tally(("a1",), (), ("a2",))


# ── состав её линии ──────────────────────────────────────────────────────────
def test_qmem_active_at_once_clears_pending() -> None:
    """Её `st` уже назвал поколение нового слова: оно действующее сразу, прежнее предложение не остаётся ждать."""
    pending = MembersForm("a", 2, ("a", "b", "a1", "a2"))
    word = QMem("a", 3, ("a", "b", "a1"))
    d = got(fire(row(CandData(peer=FORM, peer_next=pending)), Event(WP, word), snap(st_g=3)))
    assert d.peer == MembersForm("a", 3, ("a", "b", "a1")) and d.peer_next is None


def test_promote_guard_needs_pair() -> None:
    """Сама охрана пары требует: порядок строк такта (чистка раньше) её не заменяет."""
    pending = MembersForm("a", 2, ("a", "b", "a1", "a2"))
    r = row(CandData(peer=FORM, peer_next=pending))
    assert cand_moves.g_promote(r, qt(), snap(st_g=2))
    assert not cand_moves.g_promote(r, qt(), snap(st_g=2, paired=False))


def test_qstate_with_decision_without_pledges_ignored() -> None:
    """Решение без записи обязательств (строка положена в обход) — эпоху лидеру всё равно не возвращаю."""
    taking = Taking(e=4, nodes=NODES, stage="points", paused=False, busy=0)
    ev = Event(WP, QState("a", 6, "peer", "follower"))
    assert which(row(CandData(peer=FORM, taking=taking)), ev, snap()) == ""
    assert which(row(CandData(peer=FORM)), ev, snap()) == "Q01"


def test_emit_drops_unknown_keeps_zero_and_false() -> None:
    said = cand_moves.emit("evt_x", "v", name="", gone=None, count=0, flag=False, peer="Beta")
    assert dict(said.fields) == {"count": 0, "flag": False, "peer": "Beta"}


# ── решение ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("own, uns", [("uns", True), ("see", False), ("sus", False), ("new", False), ("held", False)])
def test_confirm_kind_dead_only_on_own_unseen(own: str, uns: bool) -> None:
    """Вид переезда `dead` — только при своём «не вижу»: пропуск ответа, «ответов ещё не было» и удержанное «вижу»
    — не оно."""
    d = got(fire(row(CandData(peer=FORM)), ct(Confirm(NODES, n=1)), snap(own=own)))
    assert d.taking is not None and d.own_uns is uns


@pytest.mark.parametrize("stage", ["ask", "points", "code", "opened"])
@pytest.mark.parametrize("block", ["manual_dns", "damper"])
def test_confirm_with_block_during_execution_no_transition(stage: str, block: str) -> None:
    """Решение уже исполняется: новое подтверждение машины ни причины запрета не пишет, ни «запись вручную» не
    говорит."""
    assert which(row(taken(stage)), ct(Confirm(NODES, n=9)), snap(block=block)) == ""


@pytest.mark.parametrize("why", ["no_voter", "hosting"])
def test_confirm_not_free_keeps_old_block_reason(why: str) -> None:
    """Запрета сейчас нет, а решение принять нельзя (голосующего нет либо приём идёт): прежняя причина запрета
    подтверждением машины не снимается — её ведёт сверка такта."""
    f = snap(block=None, own_e=None) if why == "no_voter" else snap(block=None, inn=inn("opening"))
    assert which(row(CandData(peer=FORM, auto_block="damper")), ct(Confirm(NODES, n=1)), f) == ""


def test_take_step_dead_link_clears_asked() -> None:
    d = got(fire(row(taken("confirm", asked=True)), ct(Take(NODES), decided=True), snap(peer_alive=False)))
    assert d.taking is not None and d.taking.stage == "points" and d.asked is False


@pytest.mark.parametrize("step", [Tie(), Tie(over=True), Rel(NODES), Take(NODES)])
def test_manual_cleared_only_by_settle(step: object) -> None:
    """Эпизод «запись вручную» закрывает сверка без шага: событие шага машины с тем же счётом его не трогает."""
    r = row(CandData(peer=FORM, manual=Manual(told=True, since=NOW), auto_block="manual_dns"))
    assert which(r, ct(step, tally=SEEN, no_since=None), snap()) == ""
    assert which(r, ct(None, tally=SEEN, no_since=None), snap()) == "T11"


# ── сроки просьбы и причина запрета ──────────────────────────────────────────
@pytest.mark.parametrize("stage", ["confirm", "points", "code", "opened"])
def test_ask_terms_only_in_ask_stage(stage: str) -> None:
    """Срок ответа на просьбу, согласие лидера и его срок — правила стадии просьбы: в прочих стадиях отметка начала
    стадии им не срок."""
    late = snap(now=at(3600))
    own = {"points": "P16", "opened": "P18"}.get(stage, "")         # правила самой стадии — ниже правил просьбы
    assert which(row(taken(stage)), qt(), late) == own
    assert which(row(taken(stage, asked=True)), qt(), replace(late, base=replace(late.base, peer_leaving=True))) == own
    assert which(row(taken(stage, asked=True, agreed_at=NOW)), qt(), late) == own
    assert which(row(taken("ask")), qt(), late) == "T16c"


def test_block_reason_not_written_by_refresh() -> None:
    """Причину запрета пишет подтверждение машины; сверка такта только ведёт записанную за фактом."""
    assert which(row(CandData(peer=FORM)), qt(), snap(block="damper")) == ""
    assert which(row(CandData(peer=FORM, auto_block="busy")), qt(), snap(block="damper")) == "T09"


def test_ask_no_quorum_forgets_agreement() -> None:
    """Лидер начал отдавать сам и тут же отказал большинством «да»: отметка согласия стадии просьбы в стадию точек
    не переходит."""
    d = got(fire(row(taken("ask", asked=True, agreed_at=NOW)), Event("word:ask_no", AskNo("quorum")), snap(now=at(5))))
    assert d.taking is not None and d.taking.stage == "points" and d.agreed_at is None and d.stage_at == at(5)

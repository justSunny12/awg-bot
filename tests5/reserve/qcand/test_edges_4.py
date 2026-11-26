"""test_edges_4.py — сторона кандидата в памяти: края держателя машины, оборота и входов."""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Confirm, Take
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_machine import CandMachine
from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.reserve.quorum.cand_side import GW_NO, LOG_STEP
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.wire.quorum.words import QMem, QMemOk, QTakeNo, QTakeOk
from tests5.reserve.qcand._make import FORM, TC, TQ, inn
from tests5.reserve.qcand._side import LOGGER, T, make, qview
from tests5.reserve.qcand.test_machine import BOTH, NEXT, Made, _Spy, core, mid, quo, view

ALL = frozenset({1, 2, 3})
WIDE = CandData(peer=FORM, peer_next=NEXT)


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Made:
    box = Made()
    factory = quorum_api.candidate

    def spied(*a: Any) -> Any:
        box.args.append(a)
        box.real.append(factory(*a))
        return _Spy(box.real[-1], box.calls)
    monkeypatch.setattr(quorum_api, "candidate", spied)
    return box


def _step(ev: Event, kind: type) -> bool:
    return ev.kind == TC and isinstance(getattr(ev.body, "step", None), kind)


# ── держатель машины ─────────────────────────────────────────────────────────
def test_word_refused_without_pair_whatever_the_side(spy: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(paired=False), cast(Any, "uns"), BOTH, 0.0)
    assert not m.hold.word(1, view("uns"), 0.0)
    m.sync(core(), cast(Any, "see"), BOTH, 1.0)
    assert spy.of("view_in") == [] and not m.hold.gw_sees()            # слово не запомнено


def test_word_heard_outside_ensembles_replayed_on_return_without_round(spy: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(WIDE), cast(Any, "see"), ALL, 0.0)
    assert m.hold.word(3, view("see"), 0.0)                            # узел в ансамблях: канал у машины открыт
    m.sync(core(CandData(peer=FORM)), cast(Any, "see"), ALL, 1.0)
    assert m.hold.word(3, view("uns", n=7), 2.0)                       # вне ансамблей машина его не слушает
    spy.calls.clear()
    m.sync(core(WIDE), cast(Any, "see"), ALL, 3.0)
    again = [(a, kw) for name, a, kw in spy.calls if name == "view_in"]
    assert [(a[0], a[1]) for a, _ in again] == [("a3", "uns")]
    assert again[0][1].get("n") is None                           # не голосом: номер круга машине чужой
    assert len(spy.real) == 1 and spy.real[0].episode()


def test_new_machine_opens_channels_again(spy: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), cast(Any, "uns"), BOTH, 0.0)
    assert [(a[0], a[1]) for a in spy.of("channel")] == [("a1", True), ("a2", True)]
    other = replace(T, up_s=T.up_s + 1)
    spy.calls.clear()
    m.sync(core(own=other, quo=quo(tm=other.digits())), cast(Any, "uns"), BOTH, 1.0)
    assert len(spy.real) == 2
    assert [(a[0], a[1]) for a in spy.of("channel")] == [("a1", True), ("a2", True)]


def test_word_of_just_opened_channel_is_fed_once(spy: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), cast(Any, "see"), frozenset({2}), 0.0)
    assert m.hold.word(1, view("uns"), 1.0)                            # слово пришло раньше сверки, увидевшей канал
    assert len(spy.of("view_in")) == 1
    m.sync(core(), cast(Any, "see"), BOTH, 2.0)
    assert len(spy.of("view_in")) == 1                            # второй раз — был бы лишний круг опроса


def test_forget_drops_words_too(spy: Made) -> None:
    m = CandMachine(mid)
    m.sync(core(), cast(Any, "see"), BOTH, 0.0)
    assert m.hold.word(1, view("see"), 0.0) and m.hold.gw_sees() and m.hold.heard() == (1,)
    m.hold.forget()
    assert m.hold.heard() == ()
    spy.calls.clear()
    m.sync(core(), cast(Any, "see"), BOTH, 1.0)
    assert spy.of("view_in") == [] and not m.hold.gw_sees()


# ── оборот ───────────────────────────────────────────────────────────────────
def test_word_of_gateway_outside_members_lives_until_it_joins(tmp_path: Path) -> None:
    rig = make(tmp_path, live=(1, 2, 3))
    rig.voter.view = "see"
    assert rig.side.guest_word(3, qview("uns"))                   # её состав этот шлюз ещё не назвал
    rig.side.due()
    rig.side.due()
    assert not rig.gw("qask")                                     # сама вижу, шлюзы состава молчат: эпизода нет
    assert rig.side.pair_word(QMem(l="a", g=2, members=NEXT.members))
    # слово дожило до входа узла в ансамбли: эпизод открыт, круг — всем живым шлюзам тем же входом
    assert {slot for slot, _ in rig.gw("qask")} == {1, 2, 3}


def test_word_outside_members_forgotten_with_its_channel(tmp_path: Path) -> None:
    rig = make(tmp_path, live=(1, 2, 3))
    rig.voter.view = "see"
    assert rig.side.guest_word(3, qview("uns"))
    rig.live.discard(3)
    rig.side.due()
    rig.live.add(3)                                               # новая сессия шлюза: прежнее слово не о ней
    assert rig.side.pair_word(QMem(l="a", g=2, members=NEXT.members))
    assert not rig.gw("qask")


def test_gateway_of_proposed_members_only_is_asked(tmp_path: Path) -> None:
    rig = make(tmp_path, data=WIDE, live=(1, 2, 3))
    assert rig.run(5, until=lambda: bool(rig.gw("qask")))
    assert 3 in {slot for slot, _ in rig.gw("qask")}


def test_resumed_decision_says_take_after_disk(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.blocks["dead"] = "damper"
    assert rig.run(T.hold_s + 5, until=lambda: "T08" in rig.rules())
    assert not rig.gw("qtake")
    rig.blocks.pop("dead")
    assert rig.run(T.hold_s + 30, until=lambda: "T08r" in rig.rules()), rig.rules()
    t = rig.data().taking
    assert t is not None and t.stage == "confirm"
    said = rig.gw("qtake")
    assert {slot for slot, _ in said} == {1, 2} and all(w.e == t.e and w.n == t.n for _, w in said)
    assert rig.at("disk") < rig.at("raise", t.e + 1) and rig.voter.epoch == t.e + 1


def test_failed_raise_leaves_no_mark(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.voter.raise_to = lambda name, e: False                    # голосующего в миг подъёма каждый раз нет
    rig.decide()
    assert rig.run(T.confirm_s + 6, until=lambda: "T12" in rig.rules())
    rig.side.due()
    assert rig.data().taking is None and not rig.has("rollback")  # не поднимал — откатывать нечего


def test_repeated_confirm_goes_to_unanswered_nodes_only(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData(peer=NEXT), live=(1, 2, 3)).decide()
    t = rig.data().taking
    assert t is not None
    first = rig.gw("qtake")
    assert {slot for slot, _ in first} == {1, 2, 3}
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    held = rig.data().taking
    assert held is not None and held.stage == "confirm"           # подтвердивший и свой голос — не большинство
    assert rig.run(T.confirm_s - 2, until=lambda: len(rig.gw("qtake")) > len(first)), rig.rules()
    again = rig.gw("qtake")[len(first):]
    assert {slot for slot, _ in again} == {2, 3} and all(w.e == t.e for _, w in again)
    now = rig.data().taking
    assert now is not None and set(now.nodes) == {"a1", "a2", "a3"}


def test_body_carries_machine_flags_and_wall_moments(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    ev = next(ev for ev in rig.sent if _step(ev, Confirm))
    body: Any = ev.body
    assert body.confirming and not body.decided
    edge = rig.clock.clock.moment(rig.clock.clock.now() - timedelta(seconds=T.up_s))
    assert body.no_since is not None and body.no_since <= edge    # начало окна, а не миг шага
    t = rig.data().taking
    assert t is not None
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    done: Any = next(ev for ev in rig.sent if _step(ev, Take)).body
    assert done.decided and not done.confirming


def test_own_eye_not_blinded_by_time_of_hosting(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.voter.there = False
    rig.inn = inn("opening")
    for _ in range(blind_limit(rig.own().up_s) + 5):
        rig.shift(1)
        rig.side.due()
    rig.inn = inn()
    rig.shift(1)
    rig.side.due()
    assert not rig.eye.look("a", hosting=False, up_s=rig.own().up_s).blind


# ── входы ────────────────────────────────────────────────────────────────────
def test_tick_step_failure_is_logged_and_tick_goes_on(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.fail = lambda ev: ev.kind == TQ
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        rig.side.tick()
    codes = [r.args[0] for r in caplog.records if isinstance(r.args, tuple) and r.args]
    assert codes.count(LOG_STEP) == 2                             # оба шага такта: сбой одного второй не отменяет
    assert rig.machine.hold.exists()


def test_tick_gives_promoted_members_to_machine_at_once(tmp_path: Path) -> None:
    rig = make(tmp_path, data=WIDE, live=(1, 2, 3))
    rig.side.due()
    assert rig.machine.hold.gw_live() == ("a1", "a2")
    rig.said(rig.quo(g=2, members=NEXT.members))                  # её слово назвало предложенное поколение
    rig.side.tick()
    assert rig.data().peer == NEXT and rig.data().peer_next is None
    assert rig.machine.hold.gw_live() == ("a1", "a2", "a3")


def test_proposed_generation_answered(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.side.pair_word(QMem(l="a", g=2, members=NEXT.members))
    assert rig.data().peer == FORM and rig.data().peer_next == NEXT
    assert rig.paired("qmem_ok") == [QMemOk(l="a", g=2)]
    assert rig.at("disk") < rig.at("pair")


def test_refusal_of_confirmed_node_reaches_table_with_reason(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData(peer=NEXT), live=(1, 2, 3)).decide()
    t = rig.data().taking
    assert t is not None
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    assert rig.rules()[-1] == "G01"
    assert rig.side.guest_word(1, QTakeNo(l="a", e=t.e, n=t.n, why="seen"))
    assert "G02" in rig.rules()
    now = rig.data().taking
    assert now is not None and now.ok == ()
    reply: Any = next(ev for ev in reversed(rig.sent) if ev.kind == GW_NO).body
    assert (reply.node, reply.e, reply.n, reply.why) == ("a1", t.e, t.n, "seen")

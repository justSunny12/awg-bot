"""test_turn.py — оборот стороны кандидата: шаги настоящей машины событиями настоящему автомату и словами шлюзам."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Confirm, Tie
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_model import CandData
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QAsk, QRel, QTake
from tests5.reserve.qcand._make import FORM, TC, TQ, taken
from tests5.reserve.qcand._side import T, Rig, make, qview


def _confirm(ev: Event) -> bool:
    return ev.kind == TC and isinstance(getattr(ev.body, "step", None), Confirm)


# ── опрос ────────────────────────────────────────────────────────────────────
def test_ask_goes_as_word_with_fact_epoch(tmp_path: Path) -> None:
    rig = make(tmp_path / "voter")
    rig.side.due()
    asks = rig.gw("qask")
    assert [s for s, _ in asks] == [1, 2]
    assert all(w == QAsk(l="a", g=1, e=4, n=asks[0][1].n) for _, w in asks)
    assert rig.sent == []                                         # опрос — слово, не событие автомату
    # голосующего нет — эпоха не известна
    rig = make(tmp_path / "none")
    rig.voter.there = False
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [0, 0]
    # решение в строке — его эпоха
    rig = make(tmp_path / "taking", data=taken("code", e=3, took=None))
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [3, 3]


def test_ask_epoch_two_cases(tmp_path: Path) -> None:
    # решение в строке — его эпоха, где бы ни стоял свой голосующий
    rig = make(tmp_path / "taking", data=taken("code", e=3))
    rig.voter.epoch = rig.voter.fact = 9
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [3, 3]
    # решения нет — эпоха своего голосующего
    rig = make(tmp_path / "voter", data=CandData(peer=FORM))
    rig.voter.epoch = rig.voter.fact = 9
    rig.side.due()
    assert [w.e for _, w in rig.gw("qask")] == [9, 9]


def test_ask_never_names_raised_epoch(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    assert rig.voter.epoch == 5 and rig.voter.fact == 4
    before = len(rig.gw("qask"))
    rig.run(5)
    later = rig.gw("qask")[before:]
    assert later and all(w.e == 4 for _, w in later)
    # решение снято — голосующий откатан раньше следующего опроса
    assert rig.run(T.confirm_s + 6, until=lambda: "T12" in rig.rules())
    rig.run(6)
    tail = rig.log[rig.at("rollback"):]
    stop = next((i for i, x in enumerate(tail) if x[0] == "raise"), len(tail))
    after = [x for x in tail[:stop] if x[0] == "gw" and isinstance(x[2], QAsk)]
    assert after and all(x[4] == 4 for x in after)
    assert all(w.e == 4 for _, w in rig.gw("qask"))


def test_ask_without_channel_is_harmless(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.say_ok = False                                            # канал закрылся между сверкой и словом
    rig.side.due()
    tried = [x for x in rig.log if x[0] == "gw"]
    assert tried and not rig.gw("qask") and rig.sent == [] and rig.rules() == []
    rig.say_ok = True
    assert rig.run(8, until=lambda: bool(rig.gw("qask")))         # машина повторяет круг сама


# ── подтверждение ────────────────────────────────────────────────────────────
def test_confirm_writes_then_disk_then_raise_then_qtake(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    disk = next(i for i, x in enumerate(rig.log) if x[0] == "disk" and x[1][-1:] == ("T06",))
    written = rig.log[disk][2].taking
    assert written is not None and written.stage == "confirm" and rig.log[disk][2].took is not None
    up = rig.at("raise", 5)
    first = next(i for i, x in enumerate(rig.log) if x[0] == "gw" and isinstance(x[2], QTake))
    assert disk < up < first
    assert rig.log[first][4] == 5                                 # к слову голосующий уже поднят
    assert [x for x in rig.log[:disk] if x[0] in ("raise", "epoch_in", "rollback")] == []


def test_qtake_goes_to_step_nodes_with_row_epoch(tmp_path: Path) -> None:
    form = MembersForm("a", 1, ("a", "b", "a1", "a2", "a3"))
    rig = make(tmp_path, data=CandData(peer=form), live=(1, 2, 3))
    assert rig.run(T.hold_s + 5, says={3: "see"}, until=lambda: bool(rig.gw("qtake")))
    t = rig.data().taking
    assert t is not None and t.e == 4 and t.nodes == ("a1", "a2")
    takes = rig.gw("qtake")
    assert [s for s, _ in takes] == [1, 2]                        # видящий шлюз в решение не вошёл
    assert all(w == QTake(l="a", e=4, n=t.n, how="vote") for _, w in takes)
    assert rig.voter.epoch == 5                                   # эпоха слова — решения, не поднятая


def test_disk_failure_holds_the_words(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.disk_fail = True
    assert rig.run(T.hold_s + 5, until=lambda: "T06" in rig.rules())
    assert rig.data().taking is not None
    assert not rig.gw("qtake") and not rig.has("raise") and not rig.has("disk") and rig.voter.epoch == 4
    rig.disk_fail = False
    assert rig.run(T.confirm_s, until=lambda: bool(rig.gw("qtake")))
    disk, up = rig.at("disk"), rig.at("raise", 5)
    first = next(i for i, x in enumerate(rig.log) if x[0] == "gw" and isinstance(x[2], QTake))
    assert disk < up < first and rig.log[disk][2].taking is not None
    assert rig.rules()[-1] == "T06r"


def test_confirm_blocked_drops_machine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.blocks["dead"] = "busy"
    assert rig.run(T.hold_s + 5, until=lambda: any(_confirm(ev) for ev in rig.sent))
    assert rig.data().taking is None and rig.data().auto_block == "busy"
    assert not rig.machine.hold.confirming() and not rig.machine.hold.decided()
    assert not rig.gw("qtake") and not rig.has("raise") and not rig.has("disk")


def test_confirm_paused_drops_machine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.blocks["dead"] = "damper"
    assert rig.run(T.hold_s + 5, until=lambda: "T08" in rig.rules())
    t = rig.data().taking
    assert t is not None and t.stage == "code" and t.paused
    assert not rig.machine.hold.confirming()
    assert not rig.gw("qtake") and not rig.has("raise")


def test_take_step_reaches_table(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    # подтвердивший шлюз и свой голос — большинство из трёх: шаг машины идёт тем же входом
    assert rig.side.guest_word(1, _ok(t.e, t.n))
    assert rig.rules()[-1] == "T06t"
    t = rig.data().taking
    assert t is not None and t.stage == "ask" and t.ok == ("a1",)
    assert rig.machine.hold.decided() and not rig.machine.hold.confirming()
    assert rig.voter.epoch == 5 and not rig.has("rollback")


def test_rel_step_releases(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    assert rig.run(T.confirm_s + 6, until=lambda: "T12" in rig.rules())
    d = rig.data()
    assert d.taking is None and d.took is None and not rig.machine.hold.confirming()
    assert rig.has("rollback") and rig.voter.epoch == 4
    assert not rig.gw("qrel")                                     # слово снятия — действием автомата
    rig.pump()
    assert rig.gw("qrel") == [(1, QRel(l="a", e=4)), (2, QRel(l="a", e=4))]


def test_tie_step_sends_nothing(tmp_path: Path) -> None:
    rig = make(tmp_path, data=CandData(peer=MembersForm("a", 1, ("a", "b", "a1"))), live=(1,))
    rig.voter.view = "see"
    seen: list[Any] = []
    steps = rig.machine.hold.steps

    def spied(now: float) -> Any:
        got = steps(now)
        seen.extend(got)
        return got
    rig.machine.hold.steps = spied
    assert rig.side.guest_word(1, qview("uns"))
    rig.run(T.tie_s + 5)
    assert any(isinstance(s, Tie) for s in seen)
    assert rig.sent == [] and rig.rules() == []
    assert {x[2].KIND for x in rig.log if x[0] == "gw"} == {"qask"}


# ── такт ─────────────────────────────────────────────────────────────────────
def test_settle_once_per_tick_after_steps(tmp_path: Path) -> None:
    rig = make(tmp_path)
    stepped = 0
    for _ in range(T.hold_s + 5):
        rig.shift(1)
        start = len(rig.sent)
        rig.side.tick()
        part = rig.sent[start:]
        rig.answer()
        ticks: list[Any] = [ev for ev in part if ev.kind == TC]
        last: Any = part[-2].body
        assert [ev.kind for ev in part] == [TC] * len(ticks) + [TQ] * 2
        assert getattr(part[-1].body, "step", None) == "code_link_watch"
        assert ticks and ticks[-1].body.step is None
        assert all(ev.body.step is not None for ev in ticks[:-1])
        assert last.step == "refresh"
        stepped += len(ticks) - 1
    assert stepped >= 1 and "T06" in rig.rules()


def test_no_machine_no_candidate_event(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.said(rig.quo(active=False))
    rig.side.tick()
    assert not rig.machine.hold.exists()
    assert [ev.kind for ev in rig.sent] == [TQ] * 2


def test_failed_event_syncs_machine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.fail = _confirm
    with pytest.raises(RuntimeError):
        rig.run(T.hold_s + 5)
    assert not rig.machine.hold.confirming() and rig.data().taking is None
    assert not rig.gw("qtake") and not rig.has("raise") and rig.voter.epoch == 4
    rig.fail = None
    assert rig.run(T.confirm_s, until=lambda: bool(rig.gw("qtake")))
    assert rig.rules()[-1] == "T06" and rig.machine.hold.confirming()


def test_wait_s(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.said(rig.quo(active=False))
    rig.side.due()
    assert rig.side.wait_s() is None
    rig.said(rig.quo())
    rig.side.due()
    now = rig.clock.monotonic()
    at = rig.machine.hold.deadline(now)
    assert at is not None and at > now and rig.side.wait_s() == at - now
    rig.shift(60)
    assert rig.side.wait_s() == 0.0


def _ok(e: int, n: int) -> Any:
    from awgbot.agent.wire.quorum.words import QTakeOk
    return QTakeOk(l="a", e=e, n=n)


__all__: list[str] = []
_ = Rig

"""test_side_epoch.py — эпоха своего голосующего о линии второй стороны, взгляд заново после возврата, строка о
расхождении цифр, замки стороны кандидата."""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.reserve.quorum.cand_model import CandData, InFailed
from awgbot.agent.reserve.quorum.cand_turn import LOG_TIMING
from awgbot.agent.wire.pair.st import StJrn, StJrnMine
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.words import QTakeOk
from tests5.reserve.qcand._make import FORM, inn, taken
from tests5.reserve.qcand._side import LOGGER, T, Rig, make


def _ins(rig: Rig) -> list[tuple[Any, ...]]:
    return [x for x in rig.log if x[0] == "epoch_in"]


def _asked(tmp_path: Path) -> Rig:
    """Решение подтверждено и ждёт ответа её лидера: голосующий поднят своим «забираю»."""
    rig = make(tmp_path).decide()
    t = rig.data().taking
    assert t is not None
    assert rig.side.guest_word(1, QTakeOk(l="a", e=t.e, n=t.n))
    t = rig.data().taking
    assert t is not None and t.stage == "ask" and rig.voter.epoch == 5
    return rig


# ── эпоха линии — факт ───────────────────────────────────────────────────────
@pytest.mark.parametrize("case, expect", [("mark", 9), ("inn", 8), ("st", 7), ("st_no_jrn", None), ("above", None)])
def test_voter_raised_to_line_epoch(tmp_path: Path, case: str, expect: int | None) -> None:
    rig = make(tmp_path, data=CandData(peer=FORM, line_e=9 if case in ("mark", "above") else 0))
    if case == "inn":
        rig.inn = inn("idle", epoch=8)
    elif case == "st":
        mine = StJrnMine(line="a", e=7, holder="self", applied=0, acked=0)
        rig.said(rig.quo(), jrn=StJrn(on=True, mine=mine))
    elif case == "above":
        rig.voter.epoch = rig.voter.fact = 12
    rig.side.due()
    rig.side.due()
    if expect is None:
        assert _ins(rig) == []
    else:
        assert _ins(rig) == [("epoch_in", expect)] and rig.voter.fact == expect and rig.voter.epoch == expect
    assert not rig.has("raise") and not rig.has("rollback")


# ── подъём своим «забираю» ───────────────────────────────────────────────────
def test_opened_decision_raises_after_restart(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken("opened", e=4))
    rig.side.due()
    rig.side.due()
    assert [x for x in rig.log if x[0] == "raise"] == [("raise", 5)] and rig.voter.epoch == 5
    rig.restart()
    assert rig.voter.epoch == 4
    rig.side.due()
    rig.side.due()
    assert [x for x in rig.log if x[0] == "raise"] == [("raise", 5)] * 2 and rig.voter.epoch == 5
    assert not rig.has("rollback") and rig.voter.fact == 4
    # голосующего ещё нет — подъём повторяет следующая сверка
    late = make(tmp_path / "late", data=taken("opened", e=4))
    late.voter.there = False
    late.side.due()
    late.voter.there = True
    late.side.due()
    late.side.due()
    assert [x for x in late.log if x[0] == "raise"] == [("raise", 5)]
    # решение в другой стадии после перезапуска голосующего не поднимает
    other = make(tmp_path / "ask", data=taken("ask"))
    other.side.due()
    assert not other.has("raise")


@pytest.mark.parametrize("case, back", [("rel", True), ("ask_no", False), ("in_failed", True), ("own_back", True)])
def test_rollback_when_decision_gone(tmp_path: Path, case: str, back: bool) -> None:
    if case == "rel":
        rig = make(tmp_path).decide()
        assert rig.run(T.confirm_s + 6, until=lambda: "T12" in rig.rules())
    elif case == "ask_no":
        rig = _asked(tmp_path)
        rig.side.ask_no(AskNo("busy"))
        assert rig.rules()[-1] == "T38b"
        rig.side.due()
    elif case == "in_failed":
        rig = _asked(tmp_path)
        assert rig.send("in:failed", InFailed(why="step_timeout")) == "I02f"
        assert not rig.has("rollback") and rig.machine.decided()  # событие соседа — мимо стороны
        rig.side.due()
        assert not rig.machine.decided() and not rig.machine.confirming()
    else:
        rig = make(tmp_path).decide()
        rig.voter.view = "see"
        rig.side.tick()
    d = rig.data()
    if back:
        assert d.taking is None and d.took is None
        assert [x for x in rig.log if x[0] == "rollback"] == [("rollback",)] and rig.voter.epoch == 4
        rig.side.due()
        assert len([x for x in rig.log if x[0] == "rollback"]) == 1
    else:
        assert d.taking is not None and not rig.has("rollback") and rig.voter.epoch == 5


def test_rollback_waits_for_pledges_gone(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken("opened", e=4))
    rig.side.due()
    assert rig.voter.epoch == 5
    core = rig.reader.core
    left: dict[str, Any] = {"taking": None}

    def cut(cur: Any) -> Any:
        c = core(cur)
        return replace(c, d=replace(c.d, **left))
    rig.reader.core = cut                                         # решения в снимке уже нет, обязательства шлюзов есть
    rig.side.due()
    assert not rig.has("rollback") and rig.voter.epoch == 5
    left["took"] = None
    rig.side.due()
    assert rig.has("rollback") and rig.voter.epoch == 4


def test_served_keeps_epoch(tmp_path: Path) -> None:
    rig = make(tmp_path).decide()
    assert rig.voter.epoch == 5 and rig.voter.fact == 4
    rig.inn = inn("serving", epoch=5)
    assert rig.send("in:serving") == "I01"
    start = len(rig.epochs)
    rig.side.due()
    rig.side.due()
    assert rig.data().taking is None and rig.data().took is None
    assert rig.voter.fact == 5 and rig.voter.epoch == 5
    assert rig.epochs[start:] and all(e >= 5 for e in rig.epochs[start:])


# ── взгляд заново после возврата ─────────────────────────────────────────────
@pytest.mark.parametrize("states, again", [
    (("serving", "releasing", "idle"), True),
    (("serving", "releasing", "relaying", "idle"), True),
    (("serving", "relaying"), True),
    (("opening", "relaying", "idle"), True),
    (("opening", "idle"), False),
    (("serving", "idle"), False),
])
def test_restart_after_return(tmp_path: Path, states: tuple[str, ...], again: bool) -> None:
    rig = make(tmp_path)
    rig.side.due()
    for state in states:
        assert not rig.has("restart") or state != states[0]
        rig.inn = inn(state)
        rig.side.due()
    rig.side.due()
    rig.inn = inn("idle")
    rig.side.due()
    rig.side.due()
    assert len([x for x in rig.log if x[0] == "restart"]) == (1 if again else 0)


# ── расхождение цифр ─────────────────────────────────────────────────────────
def test_timing_line_once_per_value(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig = make(tmp_path)
    own = rig.own()
    one, two = replace(own, up_s=own.up_s + 1).digits(), replace(own, up_s=own.up_s + 2).digits()

    def lines() -> list[logging.LogRecord]:
        return [r for r in caplog.records if isinstance(r.args, tuple) and r.args and r.args[0] == LOG_TIMING]

    rig.side.due()
    assert lines() == []
    rig.said(rig.quo(tm=one))
    rig.side.due()
    rig.side.tick()
    assert len(lines()) == 1 and lines()[0].levelno == logging.WARNING and not rig.machine.exists()
    rig.said(rig.quo(tm=two))
    rig.side.due()
    rig.side.due()
    assert len(lines()) == 2
    rig.said(rig.quo())                                           # сошлись: память о сказанном снята
    rig.side.due()
    assert len(lines()) == 2 and rig.machine.exists()
    rig.said(rig.quo(tm=two))
    rig.side.due()
    assert len(lines()) == 3
    # расхождение, названное ею самой причиной с правилом, — не расхождение с моими цифрами
    rig.said(rig.quo(why=("timing:up",)))
    rig.side.due()
    assert len(lines()) == 3


# ── замки ────────────────────────────────────────────────────────────────────
def test_locks(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.due()
    inside, go = threading.Event(), threading.Event()

    def hold() -> None:
        inside.set()
        go.wait(10)
    rig.hook = hold
    worker = threading.Thread(target=rig.side.due)
    worker.start()
    assert inside.wait(10)                                        # вход стороны идёт: замок входов занят
    got: list[Any] = []

    def reads() -> None:
        machine, now = rig.machine, rig.clock.monotonic()
        got.append((machine.exists(), machine.gw_sees(), machine.gw_live(), machine.hold_mark(now)))
        got.append(rig.side.wait_s())
        rig.side.unpaired()
        got.append("unpaired")
    reader = threading.Thread(target=reads)
    reader.start()
    reader.join(10)
    stuck = reader.is_alive()
    go.set()
    worker.join(10)
    assert not stuck and not worker.is_alive()
    assert got[0] == (True, False, ("a1", "a2"), False) and got[-1] == "unpaired"

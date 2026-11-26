"""test_side_misc.py — такт стороны кандидата (шаги такта автомата, запуск открытия в такте) и её слово о плановой
паузе."""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.reserve.quorum.cand_side import LOG_STEP
from awgbot.agent.wire.quorum.words import QPause
from tests5.reserve.qcand._exec import READY, drops, inputs, logged, reached, share, stage_of
from tests5.reserve.qcand._facts import keys, pkg
from tests5.reserve.qcand._make import NOW, TQ, at
from tests5.reserve.qcand._side import LOGGER, Rig, T, make


def steps(rig: Rig) -> list[str]:
    return [str(getattr(e.body, "step", "")) for e in rig.sent if e.kind == TQ]


def facts(rig: Rig) -> Any:
    with rig.kernel.tx() as cur:
        return rig.reader.facts(cur)


def pauses(rig: Rig) -> list[tuple[Any, ...]]:
    return [x for x in rig.log if x[0] == "pause"]


# ── такт ─────────────────────────────────────────────────────────────────────
def test_tick_sends_both_steps_in_order(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    assert steps(rig) == ["refresh", "code_link_watch"]
    rig.side.tick()
    assert steps(rig) == ["refresh", "code_link_watch"] * 2


def test_link_window_opens_through_tick(tmp_path: Path) -> None:
    rig = make(tmp_path, live=())
    rig.keys, rig.pkg = keys(NOW), pkg()
    rig.alive = False
    rig.said(rig.quo(active=False))                               # её кворум не решает
    rig.ses = replace(rig.ses, up=False, down_since=NOW)          # и она не на связи
    rig.side.tick()
    assert "T32" not in rig.rules()
    rig.shift(T.up_s)
    rig.side.tick()
    assert "T32" in rig.rules(), (rig.rules(), facts(rig))
    assert rig.data().code.open and rig.data().code.by == "link"


def test_second_step_runs_when_first_fails(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path)
    rig.fail = lambda ev: ev.kind == TQ and getattr(ev.body, "step", None) == "refresh"
    rig.side.tick()
    assert steps(rig) == ["refresh", "code_link_watch"]
    assert [a[0] for a in logged(caplog, LOG_STEP)] == ["refresh"]


def test_launch_failure_in_tick_is_logged_and_tick_goes_on(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = reached(tmp_path)
    rig.side.guest_word(1, share(1))
    rig.fail = lambda ev: ev.kind == READY
    with pytest.raises(RuntimeError):
        rig.side.guest_word(2, share(2))                          # во входе слова сбой уходит вызывающему
    rig.side.tick()                                               # в такте — строкой журнала, такт идёт дальше
    assert stage_of(rig) == "points" and len(inputs(rig)) == 2, rig.rules()
    assert drops(rig) == [x[1] for x in inputs(rig)]
    assert [a[0] for a in logged(caplog, LOG_STEP)] == ["launch"]
    assert steps(rig)[-2:] == ["refresh", "code_link_watch"]
    rig.fail = None
    rig.side.tick()
    assert stage_of(rig) == "opened" and len(inputs(rig)) == 3    # точки целы: запуск повторил следующий такт


# ── её слово о паузе ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("dur,until,shift,want", [
    (300, at(60), 0, 300.0),
    (0, at(60), 0, 60.0),
    (0, at(60), 120, 0.0),
    (0, "DUMMY", 0, 0.0),
], ids=["dur", "until", "until-past", "until-bad"])
def test_pause_word(tmp_path: Path, dur: int, until: str, shift: int, want: float) -> None:
    rig = make(tmp_path)
    if shift:
        rig.shift(shift)
    assert rig.side.pause_word(QPause(l="a", until=until, dur=dur)) is True
    (_, line, seconds), = pauses(rig)
    assert line == "a" and seconds == pytest.approx(want, abs=1)


def test_pause_word_foreign_or_unpaired_false(tmp_path: Path) -> None:
    rig = make(tmp_path / "foreign")
    assert rig.side.pause_word(QPause(l="b", until=at(60), dur=300)) is False
    lone = make(tmp_path / "lone", paired=False)
    assert lone.side.pause_word(QPause(l="a", until=at(60), dur=300)) is False
    assert pauses(rig) == [] and pauses(lone) == []


def test_pause_word_without_voter_true(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.voter.there = False
    assert rig.side.pause_word(QPause(l="a", until=at(60), dur=300)) is True
    assert pauses(rig) == []


def test_pause_word_sends_no_event(tmp_path: Path) -> None:
    rig = make(tmp_path)
    assert rig.side.pause_word(QPause(l="a", until=at(60), dur=300)) is True
    assert rig.sent == [] and rig.rules() == [] and [x[0] for x in rig.log] == ["pause"]

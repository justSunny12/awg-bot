"""test_exec_points.py — исполнение открытия у стороны кандидата: память точек ключа кворума, запуск процесса открытия
по точкам, уборка несостоявшегося входа."""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any, get_args

import pytest

from awgbot.agent.reserve.model import MoveFail
from awgbot.agent.reserve.pair.keys.model import M_LEN, RESERVE_X
from awgbot.agent.reserve.quorum.cand_exec import LOG_BAD, LOG_STARTED
from awgbot.agent.reserve.quorum.cand_model import InFailed
from tests5.reserve.qcand._exec import (DROP, EVENT, GEN, INPUT, READY, SHARE, bodies, collecting, drops, given,
                                        inputs, logged, reached, share, stage_of, y_of)
from tests5.reserve.qcand._facts import QBOX, Y, keys, qf
from tests5.reserve.qcand._make import NOW, inn
from tests5.reserve.qcand._side import LOGGER

WHY: MoveFail = get_args(MoveFail)[0]
BOTH = ((2, y_of(1)), (3, y_of(2)))


# ── приём точек и запуск ─────────────────────────────────────────────────────
def test_share_kept_and_launches_at_threshold(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    assert rig.side.guest_word(1, share(1)) is True
    assert rig.data().points == (2,) and inputs(rig) == [] and stage_of(rig) == "points"
    assert rig.side.guest_word(2, share(2)) is True
    assert len(inputs(rig)) == 1 and len(bodies(rig, READY)) == 1 and drops(rig) == []
    assert stage_of(rig) == "opened" and rig.rules()[-3:] == ["P39", "P39", "P40"]


def test_input_before_event(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(2, share(2))
    rig.side.guest_word(1, share(1))
    assert rig.at(INPUT) < rig.at(EVENT, READY)
    oid, by, secret = rig.inputs[-1]
    assert by == "share" and secret.points == BOTH and (secret.box, secret.t) == (QBOX, 2)
    assert [b.oid for b in bodies(rig, READY)] == [oid] and rig.log[rig.at(INPUT)][1] == oid


BAD: list[tuple[str, int, dict[str, Any]]] = [
    ("x-not-of-slot", 1, {"x": 5}),
    ("not-hex", 1, {"y": "zz" * M_LEN}),
    ("short", 1, {"y": y_of(1)[:-2]}),
    ("long", 1, {"y": y_of(1) + "ab"}),
    ("spaced", 1, {"y": y_of(1)[:2] + " " + y_of(1)[2:]}),
    ("spaced-same-length", 1, {"y": y_of(1)[:-2] + "  "}),
    ("slot-254", 254, {}),
    ("slot-0", 0, {}),
]


@pytest.mark.parametrize("slot,change", [(s, c) for _, s, c in BAD], ids=[n for n, _, _ in BAD])
def test_share_bad_form(tmp_path: Path, caplog: pytest.LogCaptureFixture, slot: int, change: dict[str, Any]) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = collecting(tmp_path)
    assert rig.side.guest_word(slot, share(slot, **change)) is True
    assert bodies(rig, SHARE) == [] and rig.data().points == () and inputs(rig) == []
    assert logged(caplog, LOG_BAD) == [(slot,)]


def test_share_foreign_line_or_unpaired_false(tmp_path: Path) -> None:
    rig = collecting(tmp_path / "foreign")
    assert rig.side.guest_word(1, share(1, l="b")) is False
    lone = collecting(tmp_path / "lone")
    lone.unpair()
    assert lone.side.guest_word(1, share(1)) is False
    assert rig.sent == [] and lone.sent == []


def test_share_outside_points_stage_not_kept(tmp_path: Path) -> None:
    # решение уже шло, но точек ещё не собирало: правило точку не взяло, в память она не легла
    asking = collecting(tmp_path / "ask", stage="ask", own=True)
    assert asking.side.guest_word(1, share(1)) is True
    assert asking.data().points == () and inputs(asking) == [] and len(bodies(asking, SHARE)) == 1

    def early(rig: Any) -> None:
        assert rig.side.guest_word(1, share(1)) is True
        assert rig.data().points == () and len(bodies(rig, SHARE)) == 1
    rig = reached(tmp_path / "confirm", early=early)
    rig.side.guest_word(2, share(2))
    assert rig.data().points == (3,) and inputs(rig) == []        # своя и одна точка шлюза: порога нет
    rig.side.guest_word(1, share(1))
    assert given(rig) == ((RESERVE_X, Y), *BOTH)


@pytest.mark.parametrize("change", [{"q_gen": GEN + 1}, {"qf": qf(GEN + 1)}], ids=["generation", "print"])
def test_share_of_other_generation_not_kept(tmp_path: Path, change: dict[str, Any]) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    assert rig.side.guest_word(1, share(1, y=y_of(1, 0x10), **change)) is True    # прежней точки не заменяет
    assert rig.side.guest_word(2, share(2, **change)) is True
    assert rig.data().points == (2,) and inputs(rig) == []
    rig.side.guest_word(2, share(2))
    assert given(rig) == BOTH


def test_same_x_replaces(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    rig.side.guest_word(1, share(1, y=y_of(1, 0x10)))
    assert rig.rules().count("P39") == 1 and inputs(rig) == []
    rig.side.guest_word(2, share(2))
    assert given(rig) == ((2, y_of(1, 0x10)), (3, y_of(2)))


def test_resent_point_taken_when_row_has_number(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    rig.restart()                                                 # номера в строке, значений в памяти нет
    rig.side.guest_word(2, share(2))
    assert rig.data().points == (2, 3) and inputs(rig) == []
    fired = rig.rules().count("P39")
    assert rig.side.guest_word(1, share(1)) is True
    assert rig.rules().count("P39") == fired and stage_of(rig) == "opened"
    assert given(rig) == BOTH


@pytest.mark.parametrize("case", ["uns", "see", "no-own-point"])
def test_own_point_only_when_unseen(tmp_path: Path, case: str) -> None:
    rig = collecting(tmp_path, own=case != "see")
    if case == "no-own-point":
        rig.keys = replace(keys(NOW, poly=GEN), y="")
    rig.side.guest_word(1, share(1))
    if case == "uns":
        assert given(rig) == ((RESERVE_X, Y), (2, y_of(1))) and stage_of(rig) == "opened"
        return
    assert inputs(rig) == [] and stage_of(rig) == "points"
    rig.side.guest_word(2, share(2))
    assert given(rig) == BOTH


def test_extra_points_all_given(tmp_path: Path) -> None:
    rig = collecting(tmp_path, own=True)
    rig.inn = inn("opening")
    for slot in (2, 1):
        rig.side.guest_word(slot, share(slot))
    assert inputs(rig) == []
    rig.inn = inn()
    rig.side.guest_word(1, share(1))
    secret = rig.inputs[-1][2]
    assert secret.points == ((RESERVE_X, Y), *BOTH) and secret.t == 2


def test_waits_for_idle(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.inn = inn("opening")
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    assert rig.data().points == (2, 3) and inputs(rig) == [] and bodies(rig, READY) == []
    rig.inn = inn()
    rig.side.guest_word(2, share(2))
    assert len(inputs(rig)) == 1 and stage_of(rig) == "opened"


@pytest.mark.parametrize("case", ["no-box", "no-threshold", "no-keys"])
def test_no_launch_without_box_or_threshold(tmp_path: Path, case: str) -> None:
    rig = collecting(tmp_path)
    rig.inn = inn("opening")
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    k = keys(NOW, poly=GEN)
    rig.keys = {"no-box": replace(k, qbox=""), "no-threshold": replace(k, thr=0), "no-keys": None}[case]
    rig.inn = inn()
    rig.side.guest_word(2, share(2))
    assert inputs(rig) == [] and bodies(rig, READY) == [] and stage_of(rig) == "points"


# ── несостоявшийся запуск ────────────────────────────────────────────────────
def test_input_dropped_when_rule_does_not_fire(tmp_path: Path) -> None:
    rig = collecting(tmp_path)

    def busy() -> None:
        rig.inn = inn("opening")                                  # факты сменились между счётом и переходом
    rig.on_input = busy
    rig.side.guest_word(1, share(1))
    assert rig.side.guest_word(2, share(2)) is True
    first = rig.inputs[-1][0]
    assert stage_of(rig) == "points" and drops(rig) == [first]
    assert rig.at(INPUT) < rig.at(EVENT, READY) < rig.at(DROP)
    rig.on_input, rig.inn = None, inn()
    rig.side.guest_word(2, share(2))
    second = rig.inputs[-1][0]
    assert second != first and drops(rig) == [first] and stage_of(rig) == "opened"
    assert given(rig) == BOTH                                     # точки целы


def test_input_dropped_when_event_fails(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    rig.fail = lambda ev: ev.kind == READY
    with pytest.raises(RuntimeError):
        rig.side.guest_word(2, share(2))
    first = rig.inputs[-1][0]
    assert drops(rig) == [first] and stage_of(rig) == "points"
    rig.fail = None
    rig.side.guest_word(2, share(2))
    assert rig.inputs[-1][0] != first and drops(rig) == [first] and given(rig) == BOTH


def test_started_input_not_dropped(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    assert stage_of(rig) == "opened"
    rig.inn = inn("opening")
    rig.side.tick()
    rig.side.due()
    rig.side.guest_word(1, share(1))
    assert drops(rig) == [] and len(inputs(rig)) == 1 and stage_of(rig) == "opened"


# ── жизнь памяти ─────────────────────────────────────────────────────────────
def test_points_forgotten_when_stage_leaves(tmp_path: Path) -> None:
    rig = collecting(tmp_path, thr=3)
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    assert rig.data().points == (2, 3) and inputs(rig) == []
    rig.send("in:failed", InFailed(why=WHY))
    assert rig.data().taking is None and rig.data().points == (), rig.rules()
    rig.side.tick()
    rig.keys = keys(NOW, poly=GEN, thr=2)                         # и при пороге, которого прежним точкам хватило бы
    assert rig.side.guest_word(3, share(3)) is True
    rig.side.tick()
    assert inputs(rig) == [] and rig.data().points == ()


def test_tick_launches_when_own_turns_unseen(tmp_path: Path) -> None:
    rig = reached(tmp_path)
    rig.voter.there = False                                       # своего взгляда нет: своя точка в счёт не идёт
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    assert inputs(rig) == [] and stage_of(rig) == "points"
    rig.voter.there = True
    rig.side.tick()
    assert stage_of(rig) == "opened", rig.rules()
    assert given(rig) == ((RESERVE_X, Y), *BOTH)


def test_new_keys_generation_drops_old_points(tmp_path: Path) -> None:
    rig = collecting(tmp_path, thr=3)
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    new = {"q_gen": GEN + 1, "qf": qf(GEN + 1)}
    rig.keys = keys(NOW, poly=GEN + 1, thr=2)                     # ключи сменили поколение посреди сбора
    rig.side.guest_word(3, share(3, **new))
    assert rig.data().points == (2, 3, 4) and inputs(rig) == []   # номеров три, точка нового поколения одна
    rig.side.guest_word(1, share(1, y=y_of(1, 0x10), **new))
    assert given(rig) == ((2, y_of(1, 0x10)), (4, y_of(3)))


def test_unpaired_forgets_points(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    rig.side.unpaired()
    rig.side.guest_word(2, share(2))
    assert rig.data().points == (2, 3) and inputs(rig) == []
    rig.side.guest_word(1, share(1))
    assert given(rig) == BOTH


def test_secret_stays_out(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = collecting(tmp_path, own=True, thr=3)
    rig.side.guest_word(1, share(1))
    rig.side.guest_word(3, share(3, y="zz" * M_LEN))
    rig.take.reset(INPUT).raises(INPUT, RuntimeError("DUMMY"))
    with pytest.raises(RuntimeError) as failed:
        rig.side.guest_word(2, share(2))
    rig.take.reset(INPUT).answer_with(INPUT, rig.take_in)
    rig.side.guest_word(2, share(2))
    assert stage_of(rig) == "opened" and len(logged(caplog, LOG_STARTED)) == 1 and len(logged(caplog, LOG_BAD)) == 1
    rig.pump()
    seen = "\n".join([repr(rig.data()), repr(rig.sent), repr(rig.log), caplog.text, str(failed.value),
                      repr(failed.value), *rig.kernel.conn().iterdump()])
    assert [s for s in (Y, QBOX, y_of(1), y_of(2), "zz" * M_LEN) if s in seen] == []

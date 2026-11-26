"""test_edges_5a.py — исполнение открытия у стороны кандидата: края счёта точек, памяти точек и слова по коду."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, get_args

import pytest

from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.model import MoveFail
from awgbot.agent.reserve.quorum.cand_model import CandData, InFailed
from awgbot.agent.wire.quorum.words import QTakeOk
from tests5.reserve.qcand._exec import GEN, collecting, drops, inputs, share, stage_of
from tests5.reserve.qcand._facts import qf
from tests5.reserve.qcand._make import FORM, NOW
from tests5.reserve.qcand._side import Rig, make
from tests5.reserve.qcand.test_exec_code import OPEN, drain, says, typed, word

WHY: MoveFail = get_args(MoveFail)[0]


def held(rig: Rig) -> tuple[int, ...]:
    """Номера точек в памяти исполнения. Чтения памяти у него нет — значения наружу не идут; тесту хватает номеров."""
    return tuple(sorted(rig.side._opener._points))


# ── счёт точек — по строке ───────────────────────────────────────────────────
def test_late_points_after_launch_place_no_input(tmp_path: Path) -> None:
    rig = collecting(tmp_path)
    for slot in (1, 2):
        rig.side.guest_word(slot, share(slot))
    assert stage_of(rig) == "opened" and len(inputs(rig)) == 1
    # приём ещё в покое, а шлюзы повторили точки: номера в строке есть, но решение их уже не собирает
    for slot in (1, 2):
        assert rig.side.guest_word(slot, share(slot)) is True
    assert len(inputs(rig)) == 1 and drops(rig) == [] and held(rig) == ()


def test_points_of_dropped_decision_not_counted(tmp_path: Path) -> None:
    rig = collecting(tmp_path, thr=3, own=True)
    rig.alive = False
    rig.side.guest_word(1, share(1))
    assert held(rig) == (2,) and inputs(rig) == []
    rig.send("in:failed", InFailed(why=WHY))                      # решение снято мимо стороны: запуск не звался
    assert rig.data().taking is None and rig.data().points == ()
    rig.decide()                                                  # новое решение — оборотом, без такта
    t = rig.data().taking
    assert t is not None
    for slot in (1, 2):
        if stage_of(rig) == "confirm":
            rig.side.guest_word(slot, QTakeOk(l="a", e=t.e, n=t.n))
    assert stage_of(rig) == "points" and rig.data().points == () and held(rig) == (2,), rig.rules()
    rig.side.guest_word(2, share(2))
    # своя точка и одна точка нового решения: прежняя в счёт не идёт — порога нет
    assert rig.data().points == (3,) and inputs(rig) == []


@pytest.mark.parametrize("change", [{"q_gen": GEN + 1}, {"qf": qf(GEN + 1)}], ids=["generation", "print"])
def test_keys_changed_in_one_field_drop_old_points(tmp_path: Path, change: dict[str, Any]) -> None:
    rig = collecting(tmp_path)
    rig.side.guest_word(1, share(1))
    assert rig.keys is not None
    rig.keys = replace(rig.keys, **change)
    assert rig.side.guest_word(2, share(2, **change)) is True
    assert rig.data().points == (2, 3) and inputs(rig) == []      # прежняя точка — другого ключа


# ── память точек ─────────────────────────────────────────────────────────────
def test_memory_cleared_at_once(tmp_path: Path) -> None:
    # точка вне сбора в памяти не задерживается
    asking = collecting(tmp_path / "ask", stage="ask")
    assert asking.side.guest_word(1, share(1)) is True
    assert held(asking) == ()
    # запуск состоялся — точки уходят сразу, не со следующим тактом
    rig = collecting(tmp_path / "go")
    rig.side.guest_word(1, share(1))
    assert held(rig) == (2,)
    rig.side.guest_word(2, share(2))
    assert stage_of(rig) == "opened" and held(rig) == ()


# ── слово по коду ────────────────────────────────────────────────────────────
def test_code_on_paused_decision_takes_live_gateways(tmp_path: Path) -> None:
    paused = Taking(e=4, nodes=(), stage="code", paused=True, busy=0)
    rig = make(tmp_path, data=CandData(peer=FORM, taking=paused, code=OPEN, stage_at=NOW, no_since=NOW, own_uns=True))
    rig.side.due()                                                # машина в памяти: живые шлюзы — её чтением
    assert rig.data().taking == paused, rig.rules()
    assert typed(rig) == "T29"
    drain(rig)
    t = rig.data().taking
    assert t is not None and (t.stage, t.nodes) == ("code", ("a1", "a2")), rig.rules()
    assert says(rig) == [(1, word()), (2, word())]

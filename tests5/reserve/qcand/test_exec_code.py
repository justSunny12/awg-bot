"""test_exec_code.py — путь по коду у стороны кандидата: «забираю» по коду действием автомата, свой голосующий, поднятый
по строке, откат после срыва."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, cast, get_args

from awgbot.agent.reserve.model import CODE_WRONG, MoveFail
from awgbot.agent.reserve.quorum.cand_model import CandData, CodeWin, InFailed
from awgbot.agent.reserve.take.model import CodeIn
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QTake
from awgbot.proto.types import Moment
from tests5.reserve.qcand._make import FORM, NOW, inn, taken
from tests5.reserve.qcand._side import Rig, make

OPEN = CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
CODE = "button:code_in"
WHY: MoveFail = get_args(MoveFail)[0]


def typed(rig: Rig) -> str:
    """Код введён: событие — как его шлёт `take`, мимо стороны."""
    return rig.send(CODE, CodeIn(oid="ab12", at=Moment(rig.clock.moment())))


def failed(rig: Rig) -> str:
    """Процесс открытия по коду отказал."""
    return rig.send("in:failed", InFailed(why=WHY, by="code", fail=cast(Any, next(iter(CODE_WRONG)))))


def word(e: int = 4) -> QTake:
    return QTake(l="a", e=e, n=0, how="code")


def says(rig: Rig) -> list[tuple[int, Any]]:
    """Ушедшие шлюзам «забираю» по коду: (слот, слово)."""
    return [(s, w) for s, w in rig.gw("qtake") if w.how == "code"]


def drain(rig: Rig) -> None:
    for _ in range(8):
        if not rig.waiting():
            return
        rig.pump()
    raise AssertionError(rig.waiting())


def raised(rig: Rig) -> list[tuple[Any, ...]]:
    return [x for x in rig.log if x[0] == "raise"]


def running(tmp_path: Path, **kw: Any) -> Rig:
    """Решение шло (просьба её лидеру), окно кода открыто."""
    return make(tmp_path, data=replace(taken("ask", **kw), code=OPEN))


def windowed(tmp_path: Path, **kw: Any) -> Rig:
    """Решения нет, окно кода открыто."""
    return make(tmp_path, data=CandData(peer=FORM, code=OPEN), **kw)


# ── слово шлюзам ─────────────────────────────────────────────────────────────
def test_code_in_says_qtake_code(tmp_path: Path) -> None:
    form = MembersForm("a", 1, ("a", "b", "a1", "a2", "a3"))
    rig = make(tmp_path, data=replace(taken("ask", e=6, nodes=("a3", "a1")), peer=form, code=OPEN), live=(1, 2, 3))
    assert typed(rig) == "T29"
    drain(rig)
    t = rig.data().taking
    assert t is not None and (t.e, t.stage, t.nodes) == (6, "code", ("a3", "a1"))
    assert says(rig) == [(1, word(6)), (3, word(6))]


def test_code_word_is_automaton_action(tmp_path: Path) -> None:
    rig = running(tmp_path)
    assert typed(rig) == "T29" and rig.waiting() == 2 and says(rig) == []
    drain(rig)
    assert says(rig) == [(1, word()), (2, word())]
    # сторона в деле не была: ни подъёма, ни диска, ни её событий
    assert not rig.has("raise") and not rig.has("disk")
    assert [e.kind for e in rig.sent if not e.kind.startswith("effect:")] == [CODE]


def test_code_keeps_nodes_of_running_decision(tmp_path: Path) -> None:
    rig = windowed(tmp_path).decide()
    t = rig.data().taking
    assert t is not None and t.stage == "confirm" and rig.machine.hold.confirming(), rig.rules()
    assert rig.data().code.open, rig.rules()
    assert typed(rig) == "T29"
    drain(rig)
    assert says(rig) == [(1, word(t.e)), (2, word(t.e))]
    rig.side.due()
    now = rig.data().taking
    assert now is not None and now.stage == "code" and not rig.machine.hold.confirming()


def test_code_takes_live_gateways_when_no_decision(tmp_path: Path) -> None:
    rig = windowed(tmp_path)
    rig.run(2)                                                    # машина в памяти: шлюзы с живым каналом — её чтением
    assert rig.data().taking is None
    assert typed(rig) == "T29"
    drain(rig)
    t = rig.data().taking
    assert t is not None and (t.e, t.nodes) == (4, ("a1", "a2")), rig.rules()
    assert says(rig) == [(1, word()), (2, word())]


def test_code_without_nodes_no_words(tmp_path: Path) -> None:
    rig = windowed(tmp_path, live=())
    rig.run(2)
    assert typed(rig) == "T29" and rig.waiting() == 0
    t = rig.data().taking
    assert t is not None and t.nodes == () and rig.data().took is None and says(rig) == []
    rig.side.due()
    assert raised(rig) == [("raise", 5)]                          # свой голосующий — и без шлюзов


def test_code_word_to_gateway_without_channel_does_not_lock_queue(tmp_path: Path) -> None:
    rig = running(tmp_path)
    rig.live.discard(1)                                           # гостевого канала шлюза больше нет
    assert typed(rig) == "T29" and rig.waiting() == 2
    rig.pump()
    assert says(rig) == [(2, word())] and rig.waiting() == 0      # слово второму шлюзу стояло следом
    assert [x[1] for x in rig.log if x[0] == "gw" and isinstance(x[2], QTake)] == [1, 2]


def test_release_follows_take_in_queue(tmp_path: Path) -> None:
    def kinds(rig: Rig, slot: int) -> list[str]:
        return [str(x[2].KIND) for x in rig.log if x[0] == "gw" and x[1] == slot]
    # слова ушли, затем срыв: каждому узлу сначала «забираю», потом отбой
    rig = running(tmp_path / "said")
    assert typed(rig) == "T29"
    drain(rig)
    assert failed(rig) == "T31"
    drain(rig)
    assert [kinds(rig, slot) for slot in (1, 2)] == [["qtake", "qrel"]] * 2
    # срыв раньше такта движка: отбой своё «забираю» не обгоняет — после отбоя оно узлу уже не идёт
    fast = running(tmp_path / "fast")
    assert typed(fast) == "T29" and failed(fast) == "T31"
    drain(fast)
    fast.pump()
    for slot in (1, 2):
        got = kinds(fast, slot)
        assert got[-1:] == ["qrel"] and "qtake" not in got[got.index("qrel"):]


# ── свой голосующий ──────────────────────────────────────────────────────────
def test_code_raises_own_voter(tmp_path: Path) -> None:
    rig = windowed(tmp_path)
    rig.side.due()
    assert not rig.has("raise")
    assert typed(rig) == "T29"
    rig.side.due()
    rig.side.due()
    assert raised(rig) == [("raise", 5)] and (rig.voter.epoch, rig.voter.fact) == (5, 4)
    assert not rig.has("rollback")
    # решение в стадии кода без введённого кода голосующего не поднимает
    waiting = make(tmp_path / "waiting", data=replace(taken("code"), code=OPEN))
    waiting.side.due()
    assert not waiting.has("raise")


def test_code_raise_retried_when_voter_appears(tmp_path: Path) -> None:
    rig = running(tmp_path)
    rig.voter.there = False
    assert typed(rig) == "T29"
    rig.side.due()
    assert raised(rig) == []
    rig.voter.there = True
    rig.side.due()
    rig.side.due()
    assert raised(rig) == [("raise", 5)]


def test_code_raise_after_restart(tmp_path: Path) -> None:
    rig = running(tmp_path)
    assert typed(rig) == "T29"
    drain(rig)
    rig.side.due()
    assert raised(rig) == [("raise", 5)] and len(says(rig)) == 2
    rig.restart()
    assert rig.voter.epoch == 4
    rig.side.due()
    rig.side.due()
    rig.pump()
    assert raised(rig) == [("raise", 5)] * 2 and rig.voter.epoch == 5
    assert len(says(rig)) == 2                                    # слова по коду второй раз нет


def test_code_failed_rolls_back_and_next_code_says_again(tmp_path: Path) -> None:
    rig = running(tmp_path)
    assert typed(rig) == "T29"
    drain(rig)
    rig.side.due()
    assert rig.voter.epoch == 5
    assert failed(rig) == "T31"
    drain(rig)
    assert [s for s, _ in rig.gw("qrel")] == [1, 2] and not rig.has("rollback")
    rig.run(2)
    d = rig.data()
    assert d.taking is None and d.code.open and not d.code.pending
    assert [x for x in rig.log if x[0] == "rollback"] == [("rollback",)] and rig.voter.epoch == 4
    assert typed(rig) == "T29"
    drain(rig)
    rig.side.due()
    assert [s for s, _ in says(rig)] == [1, 2, 1, 2], rig.rules()
    assert raised(rig) == [("raise", 5)] * 2 and rig.voter.epoch == 5


def test_code_served_keeps_epoch(tmp_path: Path) -> None:
    rig = running(tmp_path)
    assert typed(rig) == "T29"
    rig.side.due()
    assert (rig.voter.epoch, rig.voter.fact) == (5, 4)
    rig.inn = inn("serving", epoch=5)
    assert rig.send("in:serving") == "I01"
    start = len(rig.epochs)
    rig.side.due()
    rig.side.due()
    assert rig.data().taking is None and rig.data().took is None
    assert (rig.voter.epoch, rig.voter.fact) == (5, 5)
    assert rig.epochs[start:] and all(e >= 5 for e in rig.epochs[start:])

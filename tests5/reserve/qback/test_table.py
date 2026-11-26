"""Автомат `quorum_back`: таблица целиком — номера, события, порядок выбора, условия каждой строки по одному, итоги
переходов, проекция, начальная строка."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, get_args

import pytest

from awgbot.agent.quorum.model import Confirm, Rel, Take, Tally
from awgbot.agent.reserve.fsm.table import Event, GwSay, Send
from awgbot.agent.reserve.fsm.views import QBackView, Taking
from awgbot.agent.reserve.move.table_model import QuorumBack
from awgbot.agent.reserve.quorum import qback_table
from awgbot.agent.reserve.quorum.qback_model import (QBACK_RETRY_S, QBACK_STATES, QBackData, QBackTableEvent,
                                                     TakeReply, Took)
from awgbot.agent.reserve.quorum.qback_moves import Snap
from awgbot.agent.reserve.quorum.qback_table import EVENTS, GW_NO, GW_OK, KEY, TABLE, TB, TQ, view
from awgbot.agent.wire.quorum.words import QRel
from tests5.kit import FakeClock
from tests5.reserve.qback._make import FACTS, NODES, NOW, at, bt, fire, got, ids, qt, row, snap, taken, which
from tests5.reserve.qback._side import make

ALL = ["B50", "B02", "B04", "B12", "B06", "B06r", "B06x", "B06t", "B12r", "B13", "G01", "G02"]
CONF = Confirm(NODES, n=8)
OK = TakeReply("a1", 4, 7)
NO = TakeReply("a1", 4, 7, "seen")


def rel(*slots: int, e: int = 4) -> tuple[GwSay, ...]:
    return tuple(GwSay(slot, QRel(l="a", e=e), mine=True, once=True) for slot in slots)


# ── форма таблицы ────────────────────────────────────────────────────────────
def test_ids_are_exactly_the_table() -> None:
    full = [t.id for t in TABLE]
    assert ids() == ALL and len(set(full)) == len(full)
    assert all(i.startswith(KEY + ".") and i.count(".") == 1 for i in full)
    assert all(t.src == () for t in TABLE) and QBACK_STATES == ("watch",)       # состояние у строки одно


def test_events_cover_table() -> None:
    assert EVENTS == tuple(get_args(QBackTableEvent))
    assert all(t.event in EVENTS or t.event == "unpair" for t in TABLE)
    assert {t.event for t in TABLE} == {*EVENTS, "unpair"}


def test_order_of_choice() -> None:
    assert ids(TB) == ["B12", "B06", "B06r", "B06x", "B06t", "B12r", "B13"]
    assert ids(TQ) == ["B02", "B04"]
    assert ids("unpair") == ["B50"] and ids(GW_OK) == ["G01"] and ids(GW_NO) == ["G02"]


# ── условия строк ────────────────────────────────────────────────────────────
BASE: dict[str, tuple[Any, Event, dict[str, Any]]] = {
    "B50": (row(taken()), Event("unpair"), {}),
    "B02": (row(taken()), qt(), {"out": "home"}),
    "B04": (row(taken()), qt(), {"exists": False}),
    "B12": (row(taken()), bt(Rel(NODES)), {}),
    "B06": (row(), bt(CONF), {}),
    "B06r": (row(taken()), bt(CONF), {}),
    "B06x": (row(taken()), bt(Take(NODES)), {"back": "asking"}),
    "B06t": (row(taken()), bt(Take(NODES)), {}),
    "B12r": (row(taken()), bt(None), {}),
    "B13": (row(taken("opened")), bt(None), {}),
    "G01": (row(taken()), Event(GW_OK, OK), {}),
    "G02": (row(taken(ok=("a1",))), Event(GW_NO, NO), {}),
}
# строка, имя условия, что в основе меняется, какая строка срабатывает взамен
BREAKS: list[tuple[str, str, dict[str, Any], str]] = [
    ("B02", "empty", {"row": row()}, ""),
    ("B02", "away", {"facts": {"out": "away"}}, ""),
    ("B02", "step", {"ev": qt("qmem")}, ""),
    ("B02", "body", {"ev": Event(TQ)}, ""),
    ("B04", "none", {"row": row()}, ""),
    ("B04", "kept", {"row": row(taken("opened")), "facts": {"back": "merging"}}, ""),
    ("B04", "exists", {"facts": {"exists": True}}, ""),
    ("B04", "step", {"ev": qt("qmem")}, ""),
    ("B12", "none", {"row": row()}, ""),
    ("B12", "kept", {"row": row(taken("opened")), "facts": {"back": "merging"}}, ""),
    ("B12", "step", {"ev": bt(None, confirming=True)}, ""),
    ("B06", "taken", {"row": row(taken("opened"))}, ""),
    ("B06", "unpaired", {"facts": {"paired": False}}, ""),
    ("B06", "side", {"facts": {"side": None}}, ""),
    ("B06", "home", {"facts": {"out": "home"}}, ""),
    ("B06", "back", {"facts": {"back": "asking"}}, ""),
    ("B06", "voter", {"facts": {"own_e": None}}, ""),
    ("B06", "retry", {"row": row(QBackData(failed_at=NOW)), "now": at(QBACK_RETRY_S - 1)}, ""),
    ("B06", "step", {"ev": bt(Take(NODES))}, ""),
    ("B06r", "opened", {"row": row(taken("opened"))}, ""),
    ("B06r", "none", {"row": row()}, "B06"),
    ("B06r", "step", {"ev": bt(Take(NODES))}, "B06t"),
    ("B06x", "opened", {"row": row(taken("opened"))}, ""),
    ("B06x", "away", {"facts": {"back": "idle"}}, "B06t"),
    ("B06x", "step", {"ev": bt(CONF)}, "B06r"),
    ("B06t", "opened", {"row": row(taken("opened"))}, ""),
    ("B06t", "home", {"facts": {"out": "home"}}, "B06x"),
    ("B06t", "back", {"facts": {"back": "asking"}}, "B06x"),
    ("B12r", "opened", {"row": row(taken("opened")), "facts": {"back": "merging"}}, ""),
    ("B12r", "none", {"row": row()}, ""),
    ("B12r", "confirming", {"ev": bt(None, confirming=True)}, ""),
    ("B12r", "decided", {"ev": bt(None, decided=True)}, ""),
    ("B13", "confirm", {"row": row(taken()), "ev": bt(None, confirming=True)}, ""),
    ("B13", "back", {"facts": {"back": "merging"}}, ""),
    ("B13", "home", {"facts": {"out": "home"}}, ""),
    ("B13", "step", {"ev": bt(Take(NODES))}, ""),
    ("G01", "opened", {"row": row(taken("opened"))}, ""),
    ("G01", "epoch", {"ev": Event(GW_OK, replace(OK, e=5))}, ""),
    ("G01", "outside", {"ev": Event(GW_OK, replace(OK, node="a3"))}, ""),
    ("G01", "again", {"row": row(taken(ok=("a1",)))}, ""),
    ("G01", "body", {"ev": Event(GW_OK)}, ""),
    ("G02", "opened", {"row": row(taken("opened", ok=("a1",)))}, ""),
    ("G02", "epoch", {"ev": Event(GW_NO, replace(NO, e=5))}, ""),
    ("G02", "not_ok", {"row": row(taken())}, ""),
    ("G02", "body", {"ev": Event(GW_NO)}, ""),
]


def test_every_row_has_a_base_case() -> None:
    assert sorted(BASE) == sorted(ALL)
    assert {rule for rule, _, _, _ in BREAKS} == set(ALL) - {"B50"}      # у удаления пары условий нет


@pytest.mark.parametrize("rule", ALL)
def test_row_fires_on_its_condition(rule: str) -> None:
    r, ev, facts = BASE[rule]
    assert which(r, ev, snap(**facts)) == rule


@pytest.mark.parametrize("rule, term, change, other", BREAKS, ids=[f"{b[0]}-{b[1]}" for b in BREAKS])
def test_row_is_silent_without_each_term(rule: str, term: str, change: dict[str, Any], other: str) -> None:
    r, ev, facts = BASE[rule]
    f = snap(change.get("now", NOW), **{**facts, **change.get("facts", {})})
    assert which(change.get("row", r), change.get("ev", ev), f) == other


@pytest.mark.parametrize("facts", [{"out": "home"}, {"out": "preparing"}, {"paired": False, "out": "away"}])
def test_b02_each_way_out_of_away(facts: dict[str, Any]) -> None:
    assert which(row(taken()), qt(), snap(**facts)) == "B02"


@pytest.mark.parametrize("d", [taken(), taken("opened"), QBackData(failed_at=NOW), QBackData(no_since=NOW)])
def test_b02_fires_while_anything_is_left_and_once(d: QBackData) -> None:
    """Отъезда нет: строка срабатывает, пока в данных что-то осталось, и после себя уже молчит."""
    nxt = fire(row(d), qt(), snap(out="home"))
    assert got(nxt) == QBackData() and which(nxt.row, qt(), snap(out="home")) == ""


@pytest.mark.parametrize("facts", [{"out": "home"}, {"back": "asking"}, {"out": "home", "back": "forced"}])
def test_b06x_each_reason(facts: dict[str, Any]) -> None:
    assert which(row(taken()), bt(Take(NODES)), snap(**facts)) == "B06x"


def test_b06_waits_for_the_retry_term_and_no_longer() -> None:
    failed = row(QBackData(failed_at=NOW))
    assert which(failed, bt(CONF), snap(at(QBACK_RETRY_S - 1))) == ""
    assert which(failed, bt(CONF), snap(at(QBACK_RETRY_S))) == "B06"


@pytest.mark.parametrize("rule", ALL)
def test_no_row_moves_the_state(rule: str) -> None:
    """Смена состояния сняла бы ждущие `qrel` строки: состояние у неё одно, и ни одна строка его не трогает."""
    r, ev, facts = BASE[rule]
    nxt = fire(r, ev, snap(**facts))
    assert (nxt.row.state, nxt.row.step) == (r.state, r.step) and r.state in QBACK_STATES


@pytest.mark.parametrize("stage, back, held", [("confirm", "idle", False), ("confirm", "asking", False),
                                               ("opened", "idle", False), ("opened", "asking", True)])
def test_decision_is_kept_only_while_the_return_runs(stage: str, back: str, held: bool) -> None:
    """Держится — стадия `opened` и возврат не в покое, оба условия вместе."""
    r = row(taken(stage))
    assert which(r, qt(), snap(exists=False, back=back)) == ("" if held else "B04")
    assert which(r, bt(Rel(NODES)), snap(back=back)) == ("" if held else "B12")


# ── итоги переходов ──────────────────────────────────────────────────────────
def test_b50_clears_and_releases() -> None:
    nxt = fire(row(taken(nodes=("a2", "a1"), failed_at=NOW)), Event("unpair"), snap())
    assert got(nxt) == QBackData() and tuple(nxt.effects) == rel(1, 2)
    quiet = fire(row(QBackData(failed_at=NOW)), Event("unpair"), snap())
    assert (got(quiet), tuple(quiet.effects)) == (QBackData(), ())


def test_b02_done_return_is_silent_and_other_way_releases() -> None:
    """Событие возврату уходило — слов нет; вернулись другим путём — `qrel`."""
    done = fire(row(taken("opened", failed_at=NOW)), qt(), snap(out="home"))
    assert (got(done), tuple(done.effects)) == (QBackData(), ())
    other = fire(row(taken(failed_at=NOW)), qt(), snap(out="home"))
    assert got(other) == QBackData() and tuple(other.effects) == rel(1, 2)
    plain = fire(row(QBackData(failed_at=NOW)), qt(), snap(out="home"))
    assert (got(plain), tuple(plain.effects)) == (QBackData(), ())


@pytest.mark.parametrize("rule", ["B04", "B06x", "B12r"])
def test_release_rows_drop_the_decision_and_say_qrel(rule: str) -> None:
    r, ev, facts = BASE[rule]
    nxt = fire(replace(r, data=taken(failed_at=NOW)), ev, snap(**facts))
    assert got(nxt) == QBackData(failed_at=NOW) and tuple(nxt.effects) == rel(1, 2)
    assert nxt.sends == ()


def test_b12_releases_to_took_and_step_nodes_in_name_order_without_servers() -> None:
    """Слова `qrel` — узлам обязательств и узлам шага, по возрастанию имени; серверу слова нет."""
    nxt = fire(row(taken(nodes=("a2", "a1"))), bt(Rel(("a3", "b", "a"))), snap())
    assert got(nxt) == QBackData() and tuple(nxt.effects) == rel(1, 2, 3)
    bare = fire(row(replace(taken(), took=None)), bt(Rel(NODES)), snap())
    assert got(bare) == QBackData() and tuple(bare.effects) == ()      # обязательства не записаны — слов нет


def test_b06_writes_decision_and_obligations() -> None:
    nxt = fire(row(QBackData(failed_at=NOW)), bt(CONF, no_since=at(3)), snap(at(QBACK_RETRY_S + 5), own_e=6))
    taking = Taking(e=6, nodes=NODES, stage="confirm", paused=False, busy=0, ok=(), n=8)
    assert got(nxt) == QBackData(taking=taking, took=Took(l="a", e=6, nodes=NODES), no_since=at(3), failed_at=NOW)
    assert tuple(nxt.effects) == () and nxt.sends == ()   # слово «забираю» — не действие: его шлёт сторона
    late = fire(row(), bt(CONF, no_since=None), snap(at(9)))
    assert got(late).no_since == at(9)


def test_b06r_takes_the_new_round_and_new_nodes() -> None:
    nxt = fire(row(taken(ok=("a1",))), bt(Confirm(("a2", "a3"), n=9)), snap())
    d = got(nxt)
    assert d.taking == Taking(e=4, nodes=("a1", "a2", "a3"), stage="confirm", paused=False, busy=0, ok=("a1",), n=9)
    assert d.took == Took(l="a", e=4, nodes=("a1", "a2", "a3")) and tuple(nxt.effects) == ()


def test_b06t_opens_and_sends_the_count_to_back() -> None:
    tally = Tally(("a3",), ("a1", "a2"), ("a",))
    nxt = fire(row(taken(nodes=("a1", "a2", "a3"), ok=("a1",))), bt(Take(NODES), tally=tally), snap())
    d = got(nxt)
    assert d.taking is not None and (d.taking.stage, d.taking.ok, d.taking.nodes) == ("opened", NODES,
                                                                                      ("a1", "a2", "a3"))
    assert d.took == Took(l="a", e=4, nodes=("a1", "a2", "a3"))
    assert tuple(nxt.sends) == (Send("back", Event("quorum:back", QuorumBack(y=1, v=4))),)
    assert tuple(nxt.effects) == ()


@pytest.mark.parametrize("rule, ev, facts, slots", [
    ("B04", qt(), {"exists": False}, (1, 2)),
    ("B12", bt(Rel(("a3",))), {}, (1, 2, 3)),
    ("B13", bt(None), {}, (1, 2)),
])
def test_any_release_after_the_event_to_back_marks_the_failure(rule: str, ev: Event, facts: dict[str, Any],
                                                             slots: tuple[int, ...]) -> None:
    """Событие возврату уходило, отъезд длится, возврат в покое — срыв, какая бы строка решение ни снимала."""
    r = row(taken("opened", failed_at=NOW))
    assert which(r, ev, snap(at(40), **facts)) == rule
    nxt = fire(r, ev, snap(at(40), **facts))
    assert got(nxt) == QBackData(failed_at=at(40)) and tuple(nxt.effects) == rel(*slots)


@pytest.mark.parametrize("rule, ev, facts", [
    ("B06x", bt(Take(NODES)), {"out": "home"}),
    ("B12", bt(Rel(())), {"out": "home"}),
    ("B12r", bt(None), {"out": "home"}),
])
def test_release_before_the_event_to_back_says_qrel_wherever_the_users_are(rule: str, ev: Event,
                                                                          facts: dict[str, Any]) -> None:
    """Событие возврату не уходило: поднятое своим «забираю» — назад, и когда отъезда уже нет."""
    r = row(taken(failed_at=NOW))
    assert which(r, ev, snap(**facts)) == rule
    nxt = fire(r, ev, snap(**facts))
    assert got(nxt) == QBackData(failed_at=NOW) and tuple(nxt.effects) == rel(1, 2)


def test_release_after_a_done_return_is_silent() -> None:
    """Событие возврату уходило, и отъезда уже нет: эпоха e + 1 у шлюзов — факт, шаг `Rel` слов не шлёт."""
    nxt = fire(row(taken("opened", failed_at=NOW)), bt(Rel(NODES)), snap(out="home"))
    assert (got(nxt), tuple(nxt.effects)) == (QBackData(), ())


def test_b13_releases_and_marks_the_failure() -> None:
    """Возврат не пошёл либо сорвался: решение снято, отметка срыва — момент перехода."""
    nxt = fire(row(taken("opened")), bt(None), snap(at(40)))
    assert got(nxt) == QBackData(failed_at=at(40)) and tuple(nxt.effects) == rel(1, 2)


def test_g01_g02_keep_the_nodes() -> None:
    ok = fire(row(taken()), Event(GW_OK, OK), snap())
    assert got(ok).taking == replace(taken().taking, ok=("a1",)) and got(ok).took == taken().took
    no = fire(row(taken(ok=("a1", "a2"))), Event(GW_NO, NO), snap())
    t = got(no).taking
    assert t is not None and t.ok == ("a2",) and t.nodes == NODES       # отказавшему ещё пойдёт `qrel`


# ── проекция и сборка ────────────────────────────────────────────────────────
def test_view_projection() -> None:
    d = taken("opened", ok=("a1",))
    assert view(row(d)) == QBackView(taking=d.taking)
    assert view(row(QBackData())) == QBackView(taking=None)


def test_view_through_engine(tmp_path: Path) -> None:
    rig = make(tmp_path, data=taken())
    assert rig.engine.view(QBackView) == QBackView(taking=taken().taking)
    rig.out = "home"
    assert rig.send(TQ, qt().body) == "B02"
    assert rig.engine.view(QBackView) == QBackView(taking=None)


def test_spec_initial_row() -> None:
    class Reader:
        def facts(self, cur: Any) -> Any:
            return FACTS

    clock = FakeClock()
    spec = qback_table.spec(Reader(), clock.clock)
    first = spec.initial()
    assert (first.machine, first.state, first.step, first.episode, first.rev, first.due) == (KEY, "watch", "", "", 0,
                                                                                            None)
    assert first.data == QBackData() and first.entered == clock.moment()
    assert (spec.key, spec.states, spec.events, spec.data) == (KEY, tuple(QBACK_STATES), EVENTS, QBackData)
    assert spec.table is TABLE
    clock.shift(seconds=7)
    assert spec.facts(None) == Snap(base=FACTS, now=at(7))               # type: ignore[arg-type]

"""Приветствие переспрашивает принятую команду: шлюз принял команду (`accepted`), а итог мог потеряться — слово снято с
его очереди записью в сокет, и сессия оборвалась до чтения сервером. Команду, которую сервер ведёт, приветствие
повторяет тем же номером; срок ответа — прежний, от `accepted`; шаг, который его ход больше не ведёт, не
переспрашивается.

Цена ошибки: шлюз обновился и ответил, а ответ потерян — через полчаса он признан «не обновился», и весь парк вместе с
ним откатывается; вопрос, продлевающий срок, у мерцающей сессии откладывает итог без конца; переспрошенный шаг
отменённого хода ставит выпуск, от которого парк отказался.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, rider, upd_ack
from .test_fleet_back import FAIL, LONG_AGO, _done, _fleet, _step, _variants
from .test_fleet_hello_step import _back, _lost_step
from .test_fleet_not_back import _after_run

JOB = "updates.fleet"


def _accepted_step(make, *gws: Gw):
    """Ход до NEWER, шлюз 1 принял свой шаг."""
    u = _fleet(make, *gws)
    assert u.api.fleet_start("v" + NEWER)
    step = _step(u, 1)
    upd_ack(u.st, 1, step, "accepted", version=VERSION, step="v" + NEWER)
    return u, Store(u.st.kernel), step


def _words_of_run(u) -> int:
    return len([e for e in u.st.events.of(ev.evt_softwareUpdate_fleet_progress) if e.variant == "step"])


# ── в ходе ───────────────────────────────────────────────────────────────────

def test_an_accepted_step_is_asked_again_and_keeps_its_term(make):
    u, store, step = _accepted_step(make, Gw(1))
    before = store.gw(1)
    u.st.clock.shift(minutes=5)
    assert _back(u, 1, VERSION) == [("upd", dict(step))], "принятый шаг не переспрошен тем же словом"
    assert store.gw(1) == before, "вопрос изменил запись: срок или отметка повтора"


def test_a_lost_outcome_of_a_step_is_recovered_by_the_question(make):
    """`done` потерян, шлюз на связи снова за минуту до срока: ответ на вопрос ведёт ход дальше."""
    u, _store, step = _accepted_step(make, Gw(1), Gw(2))
    u.st.clock.shift(minutes=29)
    assert [k for k, _ in _back(u, 1, NEWER)] == ["upd"]
    _done(u, 1, step)
    _step(u, 2)
    assert u.api.run().state == "running" and u.p.fleet.words("upd_revert") == []


def test_without_an_answer_the_term_counts_from_the_acceptance(make):
    u, _store, _cmd = _accepted_step(make, Gw(1), Gw(2))
    u.st.clock.shift(minutes=29)
    _back(u, 1, VERSION)
    u.st.tick(JOB)
    assert u.api.run().state == "running"
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back") and run.reason.why == "gw_no_answer", "вопрос продлил срок"


def test_the_usual_way_is_one_step_and_one_word(make):
    """Без потерь: приветствие нового процесса, `accepted` на вопрос, `done` и ещё `done` — шаг и слово хода одни."""
    u, store, step = _accepted_step(make, Gw(1), Gw(2))
    u.st.tick(JOB)
    said = _words_of_run(u)
    _back(u, 1, NEWER)
    upd_ack(u.st, 1, step, "accepted", version=NEWER, step="v" + NEWER)
    u.st.tick(JOB)
    assert _words_of_run(u) == said, "вопрос и ответ на него дали слово хода"
    for _ in range(2):
        _done(u, 1, step)
    u.st.tick(JOB)
    assert _words_of_run(u) == said + 1
    assert [s for s in store.get_dict(RUN)["steps"] if s[0] == "gw"] == [["gw", 1, "v" + NEWER]]


def test_a_gateway_lost_after_the_acceptance_is_asked_when_it_returns(make):
    u, store, step = _accepted_step(make, Gw(1), Gw(2))
    u.p.fleet.gws[1].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    second = _step(u, 2)
    assert store.gw(1)["state"] == "lost"
    said = _words_of_run(u)
    assert _back(u, 1, NEWER) == [("upd", dict(step))]
    assert store.gw(1)["state"] == "accepted"
    u.st.tick(JOB)
    assert _words_of_run(u) == said + 1, "вернувшийся шлюз не дополнил слово хода"
    _done(u, 1, step)
    _done(u, 2, second)
    assert [s[1] for s in store.get_dict(RUN)["steps"]] == [1, 2] and u.api.run().state == "running"


def test_a_failure_answered_to_the_question_is_the_reason_of_the_rollback(make):
    u, _store, step = _accepted_step(make, Gw(1))
    u.st.clock.shift(minutes=29)
    _back(u, 1, VERSION)
    upd_ack(u.st, 1, step, "failed", version=VERSION, why=FAIL)
    run = u.api.run()
    assert run.state == "rolling_back" and (run.reason.why, run.reason.code) == ("gateway", FAIL["c"])


# ── вне хода ─────────────────────────────────────────────────────────────────

def _catchup(make, run: dict | None = None):
    u = _fleet(make, Gw(1, version=OLDER, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    if run is not None:
        store.put_dict(RUN, run)
    store.gw_put(1, {"id": "c1", "run": "", "why": "catchup", "target": "v" + VERSION, "prev": "v" + OLDER,
                     "state": "accepted", "step": "", "hold": False, "at": moment(), "tries": 0})
    return u, store


def test_a_lost_outcome_outside_a_run_is_told_once(make):
    u, _store = _catchup(make)
    u.st.clock.shift(minutes=10)
    (kind, body), = _back(u, 1, VERSION)
    u.p.fleet.gws[1].version = VERSION
    assert (kind, body["id"]) == ("upd", "c1")
    upd_ack(u.st, 1, body, "done", version=VERSION)
    u.st.clock.shift(minutes=40)
    u.st.tick(JOB)
    assert len(u.st.events.of(ev.evt_gateway_caught_up)) == 1
    assert u.st.events.of(ev.evt_gateway_catchup_failed) == []


def test_a_flickering_session_does_not_put_the_outcome_off(make):
    u, store = _catchup(make)
    at = store.gw(1)["at"]
    for _ in range(3):
        u.st.clock.shift(minutes=9)
        (_k, body), = _back(u, 1, OLDER)
        upd_ack(u.st, 1, body, "accepted", version=OLDER)
        assert store.gw(1)["at"] == at, "ответ на вопрос продлил срок"
    u.st.clock.shift(minutes=5)
    u.st.tick(JOB)
    assert _variants(u, ev.evt_gateway_catchup_failed) == ["retry"]


def test_after_a_failed_rollback_a_command_outside_the_run_is_still_asked(make):
    u, _store = _catchup(make, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rollback_failed",
                                "steps": [], "undo": 0, "revert_failed": [2]})
    assert [(k, b["id"]) for k, b in _back(u, 1, OLDER)] == [("upd", "c1")]


# ── не переспрашивается ──────────────────────────────────────────────────────

@pytest.mark.parametrize("run_id, run_state", [("r1", "rolling_back"), ("r1", "rolled_back"), ("r1", "rollback_failed"),
                                               ("r2", "running"), ("r2", "done")])
def test_an_accepted_step_the_run_no_longer_leads_is_not_asked(make, run_id, run_state):
    u, store = _lost_step(make, run_state, was="sent")
    store.put_dict(RUN, {**store.get_dict(RUN), "id": run_id})
    store.gw_put(1, {**store.gw(1), "state": "accepted", "at": moment(T0 - timedelta(minutes=5))})
    before = store.gw(1)
    assert _back(u, 1, VERSION) == [], "переспрошен шаг, от которого парк отказался"
    assert store.gw(1) == before


def test_a_gateway_lost_after_the_acceptance_of_a_cancelled_step_is_waited_for(make):
    """Пропал, уже приняв шаг: он мог его доделать — запись ждёт ответа, а не сбрасывается, как неполученная."""
    u, store = _lost_step(make, "rolled_back")
    store.gw_put(1, {**store.gw(1), "lost_from": "accepted"})
    assert _back(u, 1, VERSION) == []
    assert store.gw(1)["state"] == "accepted" and store.gw(1)["hold"]


def test_a_revert_in_flight_is_repeated_as_a_revert(make):
    u, _store = _after_run(make, minutes=5)
    assert [k for k, _ in rider(u.st).opened(1, NEWER)] == ["upd_revert"]

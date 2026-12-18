"""Шлюз, вернувшийся на связь: после действия сервера строки слотов читаются заново (откат после отказа ступени
откатывает и вернувшегося, первым); вернувшемуся после срока ответа шлюзу — минута на сдачу готового ответа (в ходе,
в откате и вне хода); откат удержания после хода, сданный в сессию, молчащему шлюзу — «откат не удался» по сроку;
невставшая ступень сервера в уже идущем откате его не держит.

Цена ошибки: шлюз, вернувшийся, пока сервер качал архив, остаётся на новом выпуске с удержанием, а сказано «откат
завершён»; готовый ответ шлюза, переподключившегося после долгой ступени, теряется — ход откатывается, догон
записан неудачным при удавшемся обновлении; откат после хода без ответа держит такт набора навсегда (чтение службы
хоста раз в такт); откат стоит лишний такт после того, как ступень сервера признана невставшей.
"""
from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto.errors import HostRefusal
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, moment, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}
LONG_AGO = T0 - timedelta(hours=1)


def _fleet(make, *gws: Gw):
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    return u


def _step(u, slot: int) -> dict:
    u.st.tick(JOB)
    s, cmd = u.p.fleet.words("upd")[-1]
    assert s == slot, f"шаг ушёл слоту {s}, а не {slot}"
    return cmd


def _done(u, slot: int, cmd: dict) -> None:
    upd_ack(u.st, slot, cmd, "done", version=NEWER)
    u.p.fleet.gws[slot].version = NEWER


def _variants(u, kind: str) -> list[str]:
    return [e.variant for e in u.st.events.of(kind)]


# ── после действия сервера строки читаются заново ────────────────────────────

def test_a_gateway_back_while_the_server_step_was_refused_is_reverted_first(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    for slot in (1, 2):
        _done(u, slot, _step(u, slot))
    fleet = u.p.fleet
    fleet.gws[2].online = False                           # переподключается после своего обновления

    def apply(*_a, **_k):
        fleet.gws[2].online = True                        # вернулся, пока служба хоста принимала ступень
        raise HostRefused(HostRefusal(op="update.apply", code="failed", why="spawn", detail="", path=""))
    u.p.host.answer_with("update.apply", apply)
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1
    reverts = [s for s, _ in fleet.words("upd_revert")]
    assert reverts == [2], f"откат после отказа ступени судил вернувшийся шлюз по строкам до неё: {reverts}"
    assert u.api.run().state == "rolling_back"


def test_a_server_step_found_not_applied_during_a_rollback_does_not_hold_it(make, caplog):
    """Шлюз 2 пропал посреди шага, сервер начал ступень; шлюз вернулся и ответил неудачей — откат; ступень сервера
    затем признана невставшей: откат идёт тем же тактом, «на ком упало» и причина — шлюза, о ступени — строка
    журнала службы."""
    u = _fleet(make, Gw(1), Gw(2))
    fleet = u.p.fleet
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    c2 = _step(u, 2)
    fleet.gws[2].online = False
    accept_apply(u.p)
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1, "ступень сервера не ушла после пропажи шлюза"
    u.st.clock.shift(minutes=2)
    fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    upd_ack(u.st, 2, c2, "failed", version=VERSION, why=FAIL)
    assert u.api.run().state == "rolling_back"
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    caplog.clear()
    u.st.tick(JOB)
    assert [s for s, _ in fleet.words("upd_revert")] == [1], "откат ждал такт после невставшей ступени"
    run = u.api.run()
    assert not run.failed_main and run.failed_slot == 2, "невставшая ступень сменила того, на ком упало"
    assert run.reason is not None and (run.reason.why, run.reason.code) == ("gateway", "install"), \
        "невставшая ступень сменила причину отката"
    assert [r for r in caplog.records if r.levelno == logging.WARNING and r.module == "server"], \
        "о невставшей ступени в журнале службы ни строки"


# ── минута вернувшемуся: вне хода ────────────────────────────────────────────

def _outside(make, since):
    """Следование вне хода, команда ушла 45 минут назад; сессия шлюза открыта в `since`."""
    u = _fleet(make, Gw(1, since=since))
    u.api.check()
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "follow", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "sent", "at": moment(T0 - timedelta(minutes=45))})
    return u


def test_a_gateway_back_after_the_term_hands_in_its_answer(make):
    u = _outside(make, T0)
    u.st.tick(JOB)
    assert "retry" not in _variants(u, "evt_gateway_catchup_failed"), "вернувшийся шлюз признан молчащим сразу"
    upd_ack(u.st, 1, {"id": "c1", "target": "v" + NEWER}, "done")
    assert _variants(u, "evt_gateway_followed") == ["up"]
    assert _variants(u, "evt_gateway_catchup_failed") == []


def test_a_gateway_back_after_the_term_and_silent_for_a_minute_failed(make):
    u = _outside(make, T0)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    (got,) = u.st.events.of("evt_gateway_catchup_failed")
    assert got.variant == "retry" and got.fields["reason"] == "gw_no_answer"


@pytest.mark.parametrize("since", [LONG_AGO, None], ids=["session_long_open", "session_moment_unknown"])
def test_a_gateway_long_in_session_is_judged_by_the_term_alone(make, since):
    u = _outside(make, since)
    u.st.tick(JOB)
    (got,) = u.st.events.of("evt_gateway_catchup_failed")
    assert got.variant == "retry" and got.fields["reason"] == "gw_no_answer"


# ── минута вернувшемуся: в ходе и в откате ───────────────────────────────────

def test_in_a_run_a_gateway_back_after_the_term_gets_a_minute(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    _step(u, 1)
    u.st.clock.shift(minutes=31)
    u.p.fleet.gws[1].since = u.st.clock.now()             # сессия открыта заново
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state == "running" and run.reason is None, "вернувшийся шлюз хода признан молчащим сразу"
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back") and run.reason is not None
    assert run.reason.why == "gw_no_answer"


def test_a_command_outside_the_run_of_a_gateway_back_holds_the_run(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_start("v" + NEWER)
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "follow", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "sent", "at": moment(T0 - timedelta(minutes=45))})
    u.st.tick(JOB)
    assert u.p.fleet.order() == [], "ход дал шлюзу вторую команду поверх его прежней"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 1
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    assert u.p.fleet.order() == [1], "молчащий минуту шлюз всё ещё держит ход"


def test_in_a_rollback_a_gateway_back_after_the_term_gets_a_minute(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1]
    u.st.clock.shift(minutes=31)
    u.p.fleet.gws[1].since = u.st.clock.now()
    u.st.tick(JOB)
    assert u.api.run().state == "rolling_back", "вернувшийся шлюз признан молчащим на откат сразу"
    u.st.clock.shift(seconds=61)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state == "rollback_failed" and run.revert_failed == [1]
    step = u.api.gateway(1).step
    assert step is not None and step.error is not None and step.error.why == "gw_revert_no_answer"


# ── откат удержания после хода — срок ответа ─────────────────────────────────

def _after_run(make, *, minutes: int = 31, pending: str = "", online: bool = True):
    """Ход откачен; шлюз 1 (давно на связи) на выпуске хода, ему ушёл откат удержания `minutes` минут назад."""
    u = _fleet(make, Gw(1, version=NEWER, online=online, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back",
                         "steps": [["gw", 1, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 1,
                         "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "reverting", "hold": True, "pending": pending,
                     "at": moment(T0 - timedelta(minutes=minutes))})
    return u, store


def test_a_revert_after_the_run_without_an_answer_fails_by_the_term(make):
    u, store = _after_run(make)
    u.st.tick(JOB)
    got = store.gw(1)
    assert got["state"] == "revert_failed" and got["error"]["why"] == "gw_revert_no_answer"
    assert not got["hold"], "удержание не снято после неудачного отката"
    assert u.p.fleet.said == []
    reads = len(u.p.host.calls_of("update.state"))
    for _ in range(4):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.state")) == reads, "неудачный откат после хода держит такт набора"


@pytest.mark.parametrize("case", ["term_not_out", "not_handed_in", "no_session"])
def test_a_revert_after_the_run_is_judged_only_handed_in_past_the_term_and_in_session(make, case):
    u, store = _after_run(make, minutes=29 if case == "term_not_out" else 31,
                          pending="upd_revert" if case == "not_handed_in" else "", online=case != "no_session")
    before = store.gw(1)
    u.st.tick(JOB)
    got = store.gw(1)
    assert got["state"] == "reverting" and got["hold"], f"откат после хода признан неудачным: {case}"
    sent = [s for s, _ in u.p.fleet.words("upd_revert")]
    assert sent == ([1] if case == "not_handed_in" else []), f"слово отката: {sent}"
    if case == "no_session":
        # сданный откат из удержания держит очередь и без сессии: такт отмечает обрыв, больше ничего не трогает
        assert got.get("off_since") and got == {**before, "off_since": got["off_since"]}, \
            "запись шлюза без сессии тронута сверх отметки обрыва"

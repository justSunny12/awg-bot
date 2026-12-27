"""Перезапуск сервера посреди набора. Ход вперёд ждёт любой шлюз без сессии `LOST_AFTER_S` — от обрыва, но не раньше
запуска процесса; не дождался — откат всего парка. Откат ждёт переподключения шлюзов: после своего шага — по записи
`expect`, иначе — первые `START_GRACE_S` жизни процесса; не дождался — идёт без них.

Цена ошибки: такт на старте, когда сессий ещё нет ни у кого, признаёт шлюзы пропавшими — парк откатывается из-за
перезагрузки сервера; ход объявляется завершённым, пока шлюзы не подтвердились новому серверу, и вернуть их уже нечем;
«откат завершён» говорится сразу, а шлюзы откатываются потом поодиночке; окно без конца держит откат за выключенным
шлюзом.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from awgbot.agent.updates._fleet.common import LOST_AFTER_S, START_GRACE_S

from ._make import NEWER, VERSION, Gw, accept_apply, release_as, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _fleet(make, *gws: Gw):
    u = make(*gws)
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    accept_apply(u.p)
    return u


def _step(u, slot: int) -> dict:
    u.st.tick(JOB)
    s, cmd = u.p.fleet.words("upd")[-1]
    assert s == slot, f"шаг ушёл слоту {s}, а не {slot}"
    return cmd


def _done(u, slot: int, cmd: dict) -> None:
    upd_ack(u.st, slot, cmd, "done", version=NEWER)
    u.p.fleet.gws[slot].version = NEWER


def _down_and_restart(u) -> datetime:
    """Агент сервера перезапущен не своим шагом: сессий ещё нет ни у кого. Ответ — момент запуска процесса."""
    for g in u.p.fleet.gws.values():
        g.online = False
    at = u.st.base.clock.now()
    u.restart()
    u.st.start()
    return at


def _back(u, *slots: int) -> None:
    for slot in slots:
        g = u.p.fleet.gws[slot]
        g.online = True
        rider(u.st).opened(slot, g.version)


def _midway(make, *gws: Gw) -> tuple[object, datetime]:
    """Ход до NEWER: шлюз 1 обновлён, дальше — перезапуск посреди хода."""
    u = _fleet(make, *gws)
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    return u, _down_and_restart(u)


def _moment(u, at: datetime, seconds: float) -> str:
    clock = u.st.base.clock
    return clock.moment(at + timedelta(seconds=seconds))


def _applies(u) -> int:
    return len(u.p.host.calls_of("update.apply"))


def test_a_restart_in_the_middle_of_a_run_waits_for_the_gateways_without_a_session(make):
    u, at = _midway(make, Gw(1), Gw(2), Gw(3))
    n = len(u.p.fleet.words("upd"))
    u.st.tick(JOB)
    assert _applies(u) == 0, "сервер обновился раньше шлюзов, которые ещё не успели переподключиться"
    assert len(u.p.fleet.words("upd")) == n, "команда ушла, пока шлюзы переподключаются"
    plan = u.api.plan()
    assert plan.wait is not None and plan.wait.why == "reconnect"
    assert plan.expect is not None and plan.expect.slots == [1, 2, 3]
    assert plan.expect.until == _moment(u, at, LOST_AFTER_S), "срок — не от запуска процесса"


def test_gateways_back_within_the_window_continue_the_run_in_its_order(make):
    u, _ = _midway(make, Gw(1), Gw(2), Gw(3))
    n = len(u.p.fleet.words("upd"))
    _back(u, 1, 2)
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == n and _applies(u) == 0, "ход не дождался шлюза 3"
    assert u.api.plan().expect.slots == [3]
    _back(u, 3)
    _done(u, 2, _step(u, 2))
    assert _applies(u) == 0
    _done(u, 3, _step(u, 3))
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")[n:]] == [2, 3]
    assert _applies(u) == 1, "ступень сервера — не после всех вернувшихся шлюзов"


def test_a_gateway_not_back_within_fifteen_minutes_of_the_restart_rolls_the_fleet_back(make):
    """Обрыв отмечен задолго до перезапуска, а срок — от запуска процесса: пока сервер лежал, вернуться было некуда."""
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    u.p.fleet.gws[3].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=14)
    at = _down_and_restart(u)
    n = len(u.p.fleet.words("upd"))
    _back(u, 1, 2)
    assert u.st.tick(JOB) == _moment(u, at, LOST_AFTER_S), "такт не проснётся к сроку пропажи"
    u.st.clock.set(at + timedelta(seconds=LOST_AFTER_S - 1))
    u.st.tick(JOB)
    assert u.api.run().state == "running" and len(u.p.fleet.words("upd")) == n
    u.st.clock.set(at + timedelta(seconds=LOST_AFTER_S))
    u.st.tick(JOB)
    run = u.api.run()
    assert (run.state, run.reason.why, run.failed_slot) == ("rolling_back", "gw_lost", 3)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1] and _applies(u) == 0


def test_without_a_server_step_a_restart_does_not_finish_the_run_on_the_first_tick(make):
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    release_as(u.monkeypatch, NEWER)                      # сервер уже на выпуске хода — ступени ему нет
    u.p.marks.installed("v" + NEWER)
    n = len(u.p.fleet.words("upd"))
    _down_and_restart(u)
    u.st.tick(JOB)
    assert u.api.run().state == "running", "ход объявлен завершённым, пока шлюзы переподключаются"
    _back(u, 1, 2, 3)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")[n:]] == [2]


def test_a_restart_in_the_middle_of_a_rollback_keeps_the_gateway_steps(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    assert u.api.run().state == "rolling_back"
    _down_and_restart(u)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state == "rolling_back" and run.undo == 1, "шаги шлюзов сняты, пока шлюзы переподключаются"
    assert not u.p.fleet.words("upd_revert")
    _back(u, 1, 2)
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1]


def _to_a_rollback(u) -> None:
    """Ход по шлюзам 1 и 2: первый обновился, второй отказал — откат решён, тактов ещё не было."""
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    assert u.api.run().state == "rolling_back"


def test_the_rollback_wakes_at_the_end_of_the_start_window_and_goes_on_without_the_offline_gateway(make):
    u = _fleet(make, Gw(1), Gw(2))
    _to_a_rollback(u)
    at = _down_and_restart(u)
    _back(u, 2)
    assert u.st.tick(JOB) == _moment(u, at, START_GRACE_S), "такт не проснётся к концу окна старта"
    expect = u.api.plan().expect
    assert expect is not None and expect.slots == [1] and expect.until == _moment(u, at, START_GRACE_S)
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S))
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back", "после окна старта откат ждёт выключенный шлюз"


def test_the_window_of_a_rollback_does_not_wait_for_a_gateway_of_another_line(make):
    u = _fleet(make, Gw(1), Gw(2))
    _to_a_rollback(u)
    u.p.fleet.gws[2].usable = False
    _down_and_restart(u)
    _back(u, 1)
    u.st.tick(JOB)
    assert u.api.plan().expect is None
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1]


def test_after_its_own_step_the_run_is_done_only_when_the_last_gateway_is_back(make):
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    assert u.api.fleet_start("v" + NEWER)
    for slot in (1, 2, 3):
        _done(u, slot, _step(u, slot))
    u.st.tick(JOB)
    assert _applies(u) == 1
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    at = _down_and_restart(u)
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    for slot, minute in ((2, 2), (1, 9), (3, 14)):
        u.st.tick(JOB)
        assert u.api.run().state == "running" and u.p.fleet.words("upd_commit") == [], "зафиксировано без всех"
        assert u.api.plan().expect.until == _moment(u, at, LOST_AFTER_S)
        u.st.clock.set(at + timedelta(minutes=minute))
        _back(u, slot)
    u.st.tick(JOB)
    assert u.api.run().state == "done"
    assert sorted(s for s, _ in u.p.fleet.words("upd_commit")) == [1, 2, 3]

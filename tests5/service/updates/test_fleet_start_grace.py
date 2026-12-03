"""Окно старта набора: процесс сервера, запущенный посреди хода не своим шагом (сбой, перезагрузка, ручной
перезапуск службы), первые `START_GRACE_S` ждёт шлюзы, которые участвовали бы, будь они на связи; после своего шага —
по записи `expect`, 15 минут, как и было.

Цена ошибки: такт на старте, когда сессий ещё нет ни у кого, судит все шлюзы недоступными — сервер обновляется раньше
оставшихся шлюзов; ход без ступени сервера объявляется завершённым при одном обновлённом шлюзе из трёх, и неудача
остальных уже не откатывает набор; «откат завершён» говорится сразу, а шлюзы откатываются потом поодиночке, и их
неудачу не слышит никто; окно без конца держит ход за выключенным шлюзом; окно ждёт шлюз другой линии или не на сборке
из выпуска — ход стоит минуту за тем, кто в нём не участвует.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from awgbot.agent.updates._fleet.common import LOST_AFTER_S, START_GRACE_S

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, release_as, rider, upd_ack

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
    assert plan.expect.until == _moment(u, at, START_GRACE_S), "окно старта — не от запуска процесса"


def test_gateways_back_within_the_window_continue_the_run_in_its_order(make):
    u, _ = _midway(make, Gw(1), Gw(2), Gw(3))
    n = len(u.p.fleet.words("upd"))
    _back(u, 1, 2)
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == n and _applies(u) == 0, "ход не дождался шлюза 3 в окне старта"
    assert u.api.plan().expect.slots == [3]
    _back(u, 3)
    _done(u, 2, _step(u, 2))
    assert _applies(u) == 0
    _done(u, 3, _step(u, 3))
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")[n:]] == [2, 3]
    assert _applies(u) == 1, "ступень сервера — не после всех вернувшихся шлюзов"


def test_a_gateway_not_back_by_the_end_of_the_window_is_skipped(make):
    u, at = _midway(make, Gw(1), Gw(2), Gw(3))
    n = len(u.p.fleet.words("upd"))
    _back(u, 1, 2)
    u.st.tick(JOB)
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S + 1))
    _done(u, 2, _step(u, 2))
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")[n:]] == [2], "окно старта держит ход за выключенным шлюзом"
    assert _applies(u) == 1
    assert u.api.plan().expect is None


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


def test_after_its_own_step_the_run_waits_by_the_record_for_fifteen_minutes(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    for slot in (1, 2):
        _done(u, slot, _step(u, slot))
    u.st.tick(JOB)                                        # ступень сервера: участники записаны в `expect`
    assert _applies(u) == 1
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.p.fleet.gws[2].online = False
    at = u.st.base.clock.now()
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S + 1))
    u.st.tick(JOB)
    assert u.api.run().state == "running", "после своего шага ход ждал только окно старта"
    expect = u.api.plan().expect
    assert expect is not None and expect.slots == [2] and expect.until == _moment(u, at, LOST_AFTER_S)
    u.st.clock.set(at + timedelta(seconds=LOST_AFTER_S))
    u.st.tick(JOB)
    assert u.api.run().state == "done"


def test_the_window_waits_neither_another_line_nor_a_build_outside_the_releases(make):
    u, _ = _midway(make, Gw(1), Gw(2, usable=False), Gw(3, version=OLDER))
    _back(u, 1)
    u.st.tick(JOB)
    assert u.api.plan().expect is None, "окно старта ждёт шлюз, который в ходе не участвует"
    assert _applies(u) == 1


def test_a_run_started_after_the_window_does_not_wait_for_an_offline_gateway(make):
    u = _fleet(make, Gw(1), Gw(2))
    at = u.st.base.clock.now()
    u.restart()
    u.st.start()
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S + 1))
    u.p.fleet.gws[1].online = False
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    assert u.p.fleet.order() == [2], "ход, начатый после окна старта, ждёт шлюз вне связи"


def _own_step_and_restart(u, *offline: int) -> datetime:
    """Ступень сервера принята (участники записаны в `expect`), процесс перезапущен новым выпуском; `offline` — шлюзы
    без сессии после перезапуска. Ответ — момент запуска процесса (он же момент планирования шага)."""
    u.st.tick(JOB)
    assert _applies(u) == 1
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    for slot in offline:
        u.p.fleet.gws[slot].online = False
    at = u.st.base.clock.now()
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    return at


def test_the_tick_wakes_at_the_end_of_the_start_window_and_then_skips_the_offline_gateway(make):
    u, at = _midway(make, Gw(1), Gw(2), Gw(3))
    n = len(u.p.fleet.words("upd"))
    _back(u, 1, 2)
    assert u.st.tick(JOB) == _moment(u, at, START_GRACE_S), "такт не проснётся к концу окна старта"
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S))
    _done(u, 2, _step(u, 2))
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")[n:]] == [2], "после окна старта ход ждёт выключенный шлюз"
    assert _applies(u) == 1


def test_after_its_own_step_the_tick_wakes_at_the_end_of_the_record_window(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    for slot in (1, 2):
        _done(u, slot, _step(u, slot))
    at = _own_step_and_restart(u, 2)
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S + 1))
    assert u.st.tick(JOB) == _moment(u, at, LOST_AFTER_S), "такт не проснётся к концу окна записи"
    assert u.api.run().state == "running"


def test_after_its_own_step_a_gateway_offline_before_it_is_waited_for_until_the_start_window_ends(make):
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    u.p.fleet.gws[3].online = False                       # вне связи ещё до хода: в `expect` его нет
    assert u.api.fleet_start("v" + NEWER)
    for slot in (1, 2):
        _done(u, slot, _step(u, slot))
    at = _own_step_and_restart(u, 1, 2)
    _back(u, 1, 2)
    assert u.st.tick(JOB) == _moment(u, at, START_GRACE_S)
    assert u.api.run().state == "running", "ход завершён, пока окно старта не кончилось"
    expect = u.api.plan().expect
    assert expect is not None and expect.slots == [3] and expect.until == _moment(u, at, START_GRACE_S)
    u.st.clock.set(at + timedelta(seconds=START_GRACE_S))
    u.st.tick(JOB)
    assert u.api.run().state == "done"

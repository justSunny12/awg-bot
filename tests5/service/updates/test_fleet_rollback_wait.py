"""Откат набора: что называет план и чего откат не ждёт. План в откате называет, кого ждёт переподключения, по
фактам, а не по прежней причине хода вперёд; после итога — ничего. Ступень (или откат сервера), не состоявшаяся в том
же процессе, ожидания переподключений не оставляет; отказ ступени, пришедший в уже начатый слушателем откат, снимает
отметку и шаг сервера тем же тактом.

Цена ошибки: экран обновлений показывает «ждёт команду вне хода» о ходе, который уже откатывается, или молчит,
пока откат ждёт шлюзы после перезапуска; откат до 15 минут ждёт шлюз, ушедший со связи за время ступени, которая
не перезапускала сервер; откат стоит до полутора минут после отказа ступени.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto.errors import HostRefusal

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, aged, host_state, moment, release_as, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _fleet(make, *gws: Gw):
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    return u


def _done(u, slot: int) -> dict:
    u.st.tick(JOB)
    s, cmd = u.p.fleet.words("upd")[-1]
    assert s == slot, f"шаг ушёл слоту {s}, а не {slot}"
    upd_ack(u.st, slot, cmd, "done", version=NEWER)
    u.p.fleet.gws[slot].version = NEWER
    return cmd


def _reverts(u) -> list[int]:
    return [s for s, _ in u.p.fleet.words("upd_revert")]


def _record(u) -> dict:
    return Store(u.st.kernel).get_dict(RUN)


# ── план в откате ────────────────────────────────────────────────────────────

def _server_reverted(make):
    """Ход: шлюз 1 обновился, сервер — тоже; шлюз 2 после сервера отказал, откат вернул сервер: прежний процесс
    встал, шлюзы ещё не переподключились."""
    u = _fleet(make, Gw(1), Gw(2, online=False))
    assert u.api.fleet_start("v" + NEWER)
    accept_apply(u.p)
    _done(u, 1)
    u.st.tick(JOB)
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    for op, value in (("update.alive", None), ("update.commit", None), ("update.revert_ready", True),
                      ("update.revert", None)):
        u.p.host.answer(op, value)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    u.st.tick(JOB)
    s2, c2 = u.p.fleet.words("upd")[-1]
    assert s2 == 2
    upd_ack(u.st, 2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    assert u.p.host.ops().count("update.revert") == 1
    release_as(u.monkeypatch, VERSION)
    host_state(u.p, busy=False)
    u.p.fleet.gws[1].online = u.p.fleet.gws[2].online = False
    u.restart()
    u.st.start()
    u.st.tick(JOB)
    assert u.api.run().state == "rolling_back"
    return u


def test_the_plan_of_a_rollback_after_a_restart_names_whom_it_waits_for(make):
    u = _server_reverted(make)
    plan = u.api.plan()
    assert plan.expect is not None and sorted(plan.expect.slots) == [1, 2] and plan.expect.until is not None
    assert plan.settled and plan.wait is not None and plan.wait.why == "reconnect"
    u.p.marks.guard(VERSION)                              # сервер посреди своего шага — ход стоит за ним
    plan = u.api.plan()
    assert not plan.settled and plan.wait is None


def test_a_rollback_begun_while_the_run_waited_for_a_command_outside_it_has_no_wait(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    s1, c1 = u.p.fleet.words("upd")[-1]
    assert s1 == 1
    u.p.fleet.gws[1].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    Store(u.st.kernel).gw_put(2, {"id": "c2", "run": "", "why": "follow", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "sent", "at": moment(u.st.clock.now())})
    u.st.tick(JOB)
    before = u.api.plan().wait
    assert before is not None and before.why == "outside"
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, VERSION)
    upd_ack(u.st, 1, c1, "failed", version=VERSION, why=FAIL)
    assert u.api.run().state == "rolling_back"
    assert u.api.plan().wait is None, "план отката назвал прежнюю причину хода вперёд"


def test_after_the_result_the_plan_names_neither_wait_nor_expect(make):
    u = _fleet(make, Gw(1))
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back",
                                      "steps": [], "undo": 0, "revert_failed": [], "failed_on": 1, "reason": "",
                                      "expect": [1], "expect_at": moment(u.st.clock.now())})
    u.api._c.mem.waits["r1"] = {"why": "releases"}        # причина хода вперёд осталась в памяти процесса
    plan = u.api.plan()
    assert plan.wait is None and plan.expect is None


def _channels(u) -> int:
    return len(u.p.fleet.slots.calls_of("channel"))


def test_the_plan_of_a_rollback_mid_server_step_names_no_expect_and_reads_no_channel(make):
    """Посреди шага сервера ход стоит за ним и шлюзов не ждёт — план повторяет такт: каналов не читает."""
    u = _server_reverted(make)
    u.p.marks.guard(VERSION)
    before = _channels(u)
    plan = u.api.plan()
    assert not plan.settled and plan.expect is None
    assert _channels(u) == before, "план посреди шага сервера читает каналы слотов"
    u.p.marks.drop("update-guard")
    plan = u.api.plan()
    assert plan.settled and plan.expect is not None and sorted(plan.expect.slots) == [1, 2]


def test_the_plan_of_a_run_forward_mid_server_step_names_no_expect_and_reads_no_channel(make):
    u = _step_accepted(make)
    assert _record(u).get("expect")
    u.p.marks.guard(NEWER)
    before = _channels(u)
    plan = u.api.plan()
    assert not plan.settled and plan.expect is None
    assert _channels(u) == before, "план посреди ступени сервера читает каналы слотов"


# ── ступень без перезапуска: ждать некого ────────────────────────────────────

def test_a_refused_step_with_a_gateway_gone_meanwhile_rolls_back_without_waiting(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1)
    _done(u, 2)
    fleet = u.p.fleet

    def apply(*_a, **_k):
        fleet.gws[2].online = False                       # ушёл со связи, пока служба хоста принимала ступень
        raise HostRefused(HostRefusal(op="update.apply", code="failed", why="spawn", detail="", path=""))
    u.p.host.answer_with("update.apply", apply)
    u.st.tick(JOB)
    assert not _record(u).get("expect"), "отказ ступени оставил ожидание переподключений"
    assert _reverts(u) == [1], "откат ждёт шлюз, ушедший за время ступени без перезапуска"
    (_s, rev), = u.p.fleet.words("upd_revert")
    fleet.gws[1].version = VERSION                        # вернулся новым процессом — его сессия несёт новую версию
    rider(u.st).opened(1, VERSION)
    upd_ack(u.st, 1, rev, "reverted", version=VERSION)
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back"
    fleet.gws[2].online = True
    rider(u.st).opened(2, NEWER)
    u.st.tick(JOB)
    assert _reverts(u) == [1, 2], "ушедший шлюз не получил откат по приветствию"


def _step_accepted(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1)
    _done(u, 2)
    accept_apply(u.p)
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1
    u.p.fleet.gws[2].online = False
    return u


def test_a_step_not_applied_in_the_same_process_rolls_back_without_waiting(make):
    u = _step_accepted(make)
    u.st.clock.shift(seconds=121)
    u.st.tick(JOB)
    assert u.api.run().state == "rolling_back"
    assert not _record(u).get("expect")
    assert _reverts(u) == [1], "откат ждёт шлюз, хотя процесс сервера тот же"


def test_a_step_not_applied_in_a_new_process_still_waits(make):
    u = _step_accepted(make)
    u.restart()
    u.st.start()
    aged(u.st)                                            # окно старта закрыто: ждёт только запись
    u.st.clock.shift(seconds=121)
    u.st.tick(JOB)
    assert u.api.run().state == "rolling_back"
    assert _record(u).get("expect"), "новый процесс снял запись ожидания: перезапуск был"
    assert _reverts(u) == []


def test_a_server_revert_not_applied_in_the_same_process_leaves_no_wait(make):
    u = _fleet(make, Gw(1), Gw(2, online=False))
    assert u.api.fleet_start("v" + NEWER)
    accept_apply(u.p)
    _done(u, 1)
    u.st.tick(JOB)
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    for op, value in (("update.alive", None), ("update.commit", None), ("update.revert_ready", True),
                      ("update.revert", None)):
        u.p.host.answer(op, value)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    u.st.tick(JOB)
    s2, c2 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, 2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    assert u.p.host.ops().count("update.revert") == 1 and _record(u).get("expect")
    u.p.fleet.gws[1].online = False
    u.st.clock.shift(seconds=121)
    u.st.tick(JOB)
    assert not _record(u).get("expect"), "откат сервера в том же процессе оставил ожидание переподключений"


# ── отказ ступени в уже начатом откате ───────────────────────────────────────

def _refused_into_a_rollback(make, code: str, why: str, caplog):
    """Шлюз 2 пропал посреди шага, сервер начал ступень; пока служба хоста её принимала, шлюз вернулся и ответил
    неудачей — слушатель начал откат; затем служба хоста отказала."""
    u = _fleet(make, Gw(1), Gw(2))
    fleet = u.p.fleet
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1)
    u.st.tick(JOB)
    s2, c2 = fleet.words("upd")[-1]
    assert s2 == 2
    fleet.gws[2].online = False
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)

    def apply(*_a, **_k):
        fleet.gws[2].online = True
        rider(u.st).opened(2, VERSION)
        upd_ack(u.st, 2, c2, "failed", version=VERSION, why=FAIL)
        raise HostRefused(HostRefusal(op="update.apply", code=code, why=why, detail="", path=""))
    u.p.host.answer_with("update.apply", apply)
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    caplog.clear()
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1, "ступень сервера не ушла"
    return u


def _the_rollback_goes_on_with_the_gateway_reason(u, caplog) -> None:
    run = u.api.run()
    assert run.state == "rolling_back" and run.server_step is None, "отметка ступени пережила отказ"
    assert _reverts(u) == [1], "откат стоит после отказа ступени"
    assert not run.failed_main and run.failed_slot == 2
    assert run.reason is not None and (run.reason.why, run.reason.code) == ("gateway", "install")
    assert all(s.slot is not None for s in run.steps), "шаг сервера остался в ходе"
    assert [r for r in caplog.records if r.levelno == logging.WARNING and r.module == "server"]


def test_a_failed_step_after_the_rollback_began_is_taken_off_in_the_same_tick(make, caplog):
    u = _refused_into_a_rollback(make, "failed", "spawn", caplog)
    _the_rollback_goes_on_with_the_gateway_reason(u, caplog)


def test_a_busy_step_after_the_rollback_began_is_taken_off_in_the_same_tick(make, caplog):
    u = _refused_into_a_rollback(make, "busy", "job", caplog)
    _the_rollback_goes_on_with_the_gateway_reason(u, caplog)
    assert "busy_at" not in _record(u), "откат ждёт свободы службы хоста, как ход вперёд"


_ = timedelta

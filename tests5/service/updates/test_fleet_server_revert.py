"""Откат и фиксация сервера в ходе: отказ службы хоста — не ответ, шаг повторяет такт; «откатывать некуда» — только
ответ «нет»; общий срок отката сервера; фиксация, не принятая службой хоста, доводится тактом. Шаг старта отдаёт
действие сервера над собой такту набора.

Цена ошибки: служба хоста на миг не ответила — и сервер остаётся на новом выпуске, шлюзы откатываются, а
администратору сказано «прежней версии нет»; откат, не запущенный с первого раза, через полторы минуты записан «сервер
не вернулся»; фиксация не сдана — прежнее сервера удержано до следующего хода; шаг старта меняет хост мимо такта.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates._fleet.common import STEP_MAX_S
from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, accept_apply, release_as, rider, upd_ack

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _calls(u, op: str) -> int:
    return len(u.p.host.calls_of(op))


def _server_stepped(make, *gws: Gw):
    """Ход: шлюз 1 обновился, сервер сделал свою ступень и встал новым процессом (фиксация принимается)."""
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    assert u.api.fleet_start("v" + NEWER)
    accept_apply(u.p)
    u.st.tick(JOB)
    (s1, c1), = u.p.fleet.words("upd")
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    u.st.tick(JOB)
    assert _calls(u, "update.apply") == 1, "ступень сервера не ушла"
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    return u


def _up(u) -> None:
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")


def _to_server_revert(make):
    """Шлюз 2 вышел на связь после ступени сервера и отказал: следующий такт откатывает сервер."""
    u = _server_stepped(make, Gw(1), Gw(2, online=False))
    u.p.host.answer("update.commit", None)
    _up(u)
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    u.st.tick(JOB)
    s2, c2 = u.p.fleet.words("upd")[-1]
    assert s2 == 2, "шлюз 2 не получил шага после сервера"
    return u, c2


def _fail_second(u, c2) -> None:
    upd_ack(u.st, 2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)


# ── откат сервера ────────────────────────────────────────────────────────────

def test_a_refused_revert_ready_is_asked_again_by_the_next_tick(make):
    u, c2 = _to_server_revert(make)
    u.p.host.refuse("update.revert_ready", "unavailable", why="connect")
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    _fail_second(u, c2)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.revert_failed_main is False and run.reason_main is None, "«не узнал» записано «откатывать некуда»"
    assert _calls(u, "update.revert_ready") == 2, "такт не спросил снова, есть ли куда откатить сервер"
    assert _calls(u, "update.revert") == 1


def test_no_previous_version_is_only_the_answer_no(make):
    u, c2 = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", False)
    _fail_second(u, c2)
    run = u.api.run()
    assert run.revert_failed_main is True and run.reason_main is not None
    assert run.reason_main.why == "server_no_prev"
    assert _calls(u, "update.revert") == 0


@pytest.mark.parametrize("code, why", [("unavailable", "connect"), ("busy", "job"), ("failed", "spawn")])
def test_a_revert_not_started_goes_again_on_the_next_tick(make, code, why):
    u, c2 = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", code, why=why)
    u.p.host.answer("update.revert", None)
    _fail_second(u, c2)
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 2, "отказ запуска отката не повторён"
    assert u.api.run().revert_failed_main is False


def test_a_revert_with_an_unknown_outcome_is_not_repeated(make):
    u, c2 = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", "timeout")
    u.p.host.answer("update.revert", None)
    _fail_second(u, c2)
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 1, "откат с неузнанным исходом запущен второй раз"
    assert u.api.run().server_step == "revert", "отметка шага отката снята — судить факт нечем"


def test_a_revert_refused_past_the_step_term_ends_server_not_back(make):
    u, c2 = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", "failed", why="spawn")
    _fail_second(u, c2)
    u.st.clock.shift(seconds=STEP_MAX_S + 1)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.revert_failed_main is True and run.reason_main is not None
    assert run.reason_main.why == "server_not_back"
    n = _calls(u, "update.revert")
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == n, "откат сервера повторяется после срока"


# ── фиксация сервера ─────────────────────────────────────────────────────────

def _to_done(u) -> None:
    for _ in range(3):
        if u.api.run().state == "done":
            return
        u.st.tick(JOB)
    assert u.api.run().state == "done", f"ход не дошёл до фиксации — {u.api.run().state!r}"


def test_a_refused_commit_is_done_by_the_next_tick(make):
    u = _server_stepped(make, Gw(1))
    u.p.host.refuse("update.commit", "unavailable", why="connect")
    u.p.host.answer("update.commit", None)
    _up(u)
    _to_done(u)
    assert _calls(u, "update.commit") == 1
    u.st.tick(JOB)
    assert _calls(u, "update.commit") == 2, "фиксацию, не принятую службой хоста, такт не повторил"
    u.st.tick(JOB)
    assert _calls(u, "update.commit") == 2, "принятая фиксация повторяется"
    assert "commit_at" not in Store(u.st.kernel).get_dict(RUN)


def test_a_commit_refused_past_the_step_term_is_given_up(make):
    u = _server_stepped(make, Gw(1))
    u.p.host.refuse("update.commit", "unavailable", why="connect")
    _up(u)
    _to_done(u)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=STEP_MAX_S + 1)
    u.st.tick(JOB)
    n = _calls(u, "update.commit")
    u.st.tick(JOB)
    assert _calls(u, "update.commit") == n, "фиксация повторяется после срока"
    assert "commit_at" not in Store(u.st.kernel).get_dict(RUN)


# ── шаг старта ───────────────────────────────────────────────────────────────

def test_the_start_step_leaves_the_server_revert_to_the_fleet_tick(make):
    """Две ступени сервера в одном ходе, сторож вернул последнюю: откат набора доходит до первой ступени сервера —
    её откатывает такт, а не шаг старта; событие об откате сторожем — сразу на старте."""
    u = make()
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + NEWEST, "prev": "", "main_prev": VERSION,
                                      "state": "running", "steps": [["main", "v" + NEWER], ["main", "v" + NEWEST]],
                                      "undo": 0, "failed_on": "", "reason": "", "revert_failed": []})
    u.p.marks.rolled(version=NEWEST, prev=NEWER)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    u.restart()
    u.st.start(after_listen=False)
    assert u.st.events.of("evt_softwareUpdate_rolled_back"), "об откате сторожем не сказано на старте"
    assert _calls(u, "update.revert_ready") == 0 and _calls(u, "update.revert") == 0, "шаг старта менял хост"
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 1, "такт не откатил сервер"

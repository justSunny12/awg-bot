"""Шаг сервера в ходе набора и занятость службы хоста: ступень не начинается, пока идёт установка или задание;
срок ожидания общий и переживает перезапуск; отказ `apply` судится по классу.

Цена ошибки: архив качается и ступень уходит поверх идущего задания; гонка «проверили — свободно, отдали — занято»
откатывает весь набор; срок без ответа службы хоста откатывает набор, пока установщик ставит выпуск, — и новая
версия встаёт посреди отката; перезапуск агента обнуляет срок, и ход ждёт без конца.
"""
from __future__ import annotations

import pytest

from ._make import NEWER, VERSION, accept_apply, host_state, release_as


def _run(make):
    u = make()
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    assert u.api.fleet_start("v" + NEWER)
    return u


def _reason(u):
    r = u.api.run().reason
    return None if r is None else (r.why, r.code)


# ── исход не узнан ───────────────────────────────────────────────────────────

def test_an_unknown_apply_outcome_and_the_new_version_up_is_done_without_revert(make):
    u = _run(make)
    u.p.host.refuse("update.apply", "timeout")
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running" and _reason(u) is None, "срок без ответа откатил набор"
    assert u.api.run().server_step == "apply", "отметка шага снята — второй такт повторил бы ступень"
    release_as(u.monkeypatch, NEWER)                     # установщик пошёл: новый процесс на выпуске хода
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    u.st.tick("updates.fleet")
    assert u.api.run().state == "done"
    assert "update.revert" not in u.p.host.ops(), "набор откатывался, хотя версия встала"


def test_an_unknown_apply_outcome_and_no_installer_is_not_applied(make):
    u = _run(make)
    u.p.host.refuse("update.apply", "unavailable", why="io")
    u.st.tick("updates.fleet")
    assert _reason(u) is None
    u.st.clock.shift(seconds=120)                        # окно запуска установщика прошло, замок свободен
    u.st.tick("updates.fleet")
    assert _reason(u) == ("server_step_not_applied", "")


# ── занято перед ступенью ────────────────────────────────────────────────────

@pytest.mark.parametrize("busy, jobs", [(True, ()), (False, ("routeprov",))])
def test_a_busy_host_holds_the_step_without_download_and_without_rollback(make, busy, jobs):
    u = _run(make)
    got = accept_apply(u.p)
    host_state(u.p, busy=busy, jobs=jobs)
    u.st.tick("updates.fleet")
    assert "update.apply" not in u.p.host.ops(), "ступень ушла поверх установки или задания"
    assert u.p.gh.downloads() == [], "архив качали, пока служба хоста занята"
    assert u.api.run().state == "running" and _reason(u) is None and u.api.run().server_step is None
    host_state(u.p)
    u.st.tick("updates.fleet")
    assert len(got) == 1, "освободилось — ступень не ушла"


@pytest.mark.parametrize("unreadable, code", [(False, "busy"), (True, "host")])
def test_busy_for_the_whole_term_rolls_back_with_the_reason(make, unreadable, code):
    from awgbot.agent.updates.model import BUSY_WAIT_S
    u = _run(make)
    if unreadable:
        u.p.host.reset("update.state").refuse("update.state", "failed", why="exit")
    else:
        host_state(u.p, jobs=("lanlists",))
    u.st.tick("updates.fleet")
    u.st.clock.shift(seconds=BUSY_WAIT_S - 1)
    u.st.tick("updates.fleet")
    assert _reason(u) is None, "откат раньше срока"
    u.st.clock.shift(seconds=2)
    u.st.tick("updates.fleet")
    assert _reason(u) == ("server_apply_failed", code)
    assert "update.apply" not in u.p.host.ops()


@pytest.mark.parametrize("why", ["job", "update"])
def test_a_busy_apply_goes_back_to_waiting_in_the_same_term(make, why):
    from awgbot.agent.updates.model import BUSY_WAIT_S
    u = _run(make)
    u.p.host.refuse("update.apply", "busy", why=why)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running" and _reason(u) is None, "гонка с проверкой откатила набор"
    assert u.api.run().server_step is None, "шаг отмечен, хотя не начат"
    host_state(u.p, busy=True)
    u.st.clock.shift(seconds=BUSY_WAIT_S + 1)            # проверка видела «свободно»: первое «занято» — ответ `apply`
    u.st.tick("updates.fleet")
    assert _reason(u) == ("server_apply_failed", "busy")


def test_a_busy_apply_then_free_is_sent_again(make):
    u = _run(make)
    u.p.host.refuse("update.apply", "busy", why="job")
    u.st.tick("updates.fleet")
    u.p.host.reset("update.apply")
    got = accept_apply(u.p)
    u.st.tick("updates.fleet")
    assert len(got) == 1 and u.api.run().server_step == "apply"
    assert len(u.p.host.calls_of("update.apply")) == 2


def test_the_first_busy_moment_survives_a_restart(make):
    from awgbot.agent.updates.model import BUSY_WAIT_S
    u = _run(make)
    host_state(u.p, jobs=("gwjoin",))
    u.st.tick("updates.fleet")
    u.st.clock.shift(seconds=BUSY_WAIT_S // 2)
    u.restart()
    u.st.start()
    u.st.tick("updates.fleet")
    assert _reason(u) is None
    u.st.clock.shift(seconds=BUSY_WAIT_S // 2 + 1)
    u.st.tick("updates.fleet")
    assert _reason(u) == ("server_apply_failed", "busy"), "перезапуск обнулил срок ожидания"

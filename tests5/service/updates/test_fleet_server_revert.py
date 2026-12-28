"""Откат и фиксация сервера в ходе: отказ службы хоста — не ответ, шаг повторяет такт; «откатывать некуда» — только
ответ «нет»; повторы запуска отката ограничены сроком от первой попытки, одна попытка на такт, слово хода — только
при первой; фиксация, не принятая службой хоста, доводится тактом. Решение об откате (слово шлюза, шаг старта)
только записывается — отметку шага и действие сервера ставит и исполняет такт набора.

Цена ошибки: служба хоста на миг не ответила — и сервер остаётся на новом выпуске, шлюзы откатываются, а
администратору сказано «прежней версии нет»; откат, не запущенный с первого раза, через полторы минуты записан «сервер
не вернулся»; фиксация не сдана — прежнее сервера удержано до следующего хода; шаг старта меняет хост мимо такта;
перезапуск между решением и тактом оставляет отметку отката без вызова — «сервер не вернулся» без попытки.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates._fleet.common import START_GRACE_S, STEP_MAX_S
from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, accept_apply, release_as, rider, upd_ack

JOB = "updates.fleet"


def _calls(u, op: str) -> int:
    return len(u.p.host.calls_of(op))


def _server_stepped(make, *gws: Gw):
    """Ход: шлюзы обновились, сервер сделал свою ступень и встал новым процессом."""
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    assert u.api.fleet_start("v" + NEWER)
    accept_apply(u.p)
    for _ in gws:
        u.st.tick(JOB)
        slot, cmd = u.p.fleet.words("upd")[-1]
        upd_ack(u.st, slot, cmd, "done", version=NEWER)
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
    """Сервер обновлён, ход ждёт шлюз 2: его ошибка (`_fail_second`) откатывает сервер."""
    u = _server_stepped(make, Gw(1), Gw(2))
    u.p.host.answer("update.commit", None)
    u.p.fleet.gws[2].online = False
    _up(u)
    u.st.tick(JOB)
    assert u.api.run().state == "running", "ход не дождался шлюза 2"
    return u


def _fail_second(u) -> None:
    """Шлюз 2 вернулся на связь прежней версией — откат начинает и ведёт один такт."""
    u.p.fleet.gws[2].online, u.p.fleet.gws[2].version = True, VERSION
    rider(u.st).opened(2, VERSION)
    u.st.tick(JOB)


# ── откат сервера ────────────────────────────────────────────────────────────

def test_the_server_returns_at_once_though_another_gateway_is_still_away(make):
    """Ступень сервера удалась, и ждать по записи об обрыве больше некого: шлюз 2 ошибся — сервер возвращается тем же
    тактом, а не через четверть часа, пока откат ждал бы шлюз 3."""
    u = _server_stepped(make, Gw(1), Gw(2), Gw(3))
    u.p.fleet.gws[2].online = u.p.fleet.gws[3].online = False
    _up(u)
    u.st.tick(JOB)
    u.st.clock.shift(seconds=START_GRACE_S + 1)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    _fail_second(u)
    assert _calls(u, "update.revert") == 1


def test_a_refused_revert_ready_is_asked_again_by_the_next_tick(make):
    u = _to_server_revert(make)
    u.p.host.refuse("update.revert_ready", "unavailable", why="connect")
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    _fail_second(u)
    assert _calls(u, "update.revert_ready") == 1, "за такт откат сервера спрошен не один раз"
    u.st.tick(JOB)
    run = u.api.run()
    assert run.revert_failed_main is False and run.reason_main is None, "«не узнал» записано «откатывать некуда»"
    assert _calls(u, "update.revert_ready") == 2, "такт не спросил снова, есть ли куда откатить сервер"
    assert _calls(u, "update.revert") == 1


def test_no_previous_version_is_only_the_answer_no(make):
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", False)
    _fail_second(u)
    run = u.api.run()
    assert run.revert_failed_main is True and run.reason_main is not None
    assert run.reason_main.why == "server_no_prev"
    assert _calls(u, "update.revert") == 0


@pytest.mark.parametrize("code, why", [("unavailable", "connect"), ("busy", "job"), ("failed", "spawn")])
def test_a_revert_not_started_goes_again_on_the_next_tick(make, code, why):
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", code, why=why)
    u.p.host.answer("update.revert", None)
    _fail_second(u)
    assert _calls(u, "update.revert") == 1, "за такт откат сервера запущен не один раз"
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 2, "отказ запуска отката не повторён"
    assert u.api.run().revert_failed_main is False


def test_a_revert_with_an_unknown_outcome_is_not_repeated(make):
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", "timeout")
    u.p.host.answer("update.revert", None)
    _fail_second(u)
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 1, "откат с неузнанным исходом запущен второй раз"
    assert u.api.run().server_step == "revert", "отметка шага отката снята — судить факт нечем"


def test_a_revert_refused_past_the_step_term_ends_server_not_back(make):
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", "failed", why="spawn")
    _fail_second(u)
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


# ── решение об откате и такт ─────────────────────────────────────────────────

def _two_server_steps(make):
    """Две ступени сервера в одном ходе, сторож вернул последнюю: сервер стоит на первой."""
    u = make()
    release_as(u.monkeypatch, NEWER)
    Store(u.st.kernel).put_dict(RUN, {"id": "r1", "tag": "v" + NEWEST, "prev": "v" + VERSION,
                                      "state": "running", "steps": [["main", "v" + NEWER], ["main", "v" + NEWEST]],
                                      "undo": 0, "failed_on": "", "reason": "", "revert_failed": []})
    u.p.marks.rolled(version=NEWEST, prev=NEWER)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    u.restart()
    u.st.start(after_listen=False)
    return u


def test_the_start_step_only_records_the_rollback(make):
    """Откат набора доходит до первой ступени сервера — её откатывает такт, а не шаг старта; на старте сказано слово хода,
    а об откате сторожем скажет его итог."""
    u = _two_server_steps(make)
    assert [e.variant for e in u.st.events.of("evt_softwareUpdate_fleet_progress")] == ["rolling_back"]
    assert u.st.events.of("evt_softwareUpdate_rolled_back") == [], "откат сторожем внутри хода сказан и событием"
    assert _calls(u, "update.revert_ready") == 0 and _calls(u, "update.revert") == 0, "шаг старта менял хост"
    r = Store(u.st.kernel).get_dict(RUN)
    assert r["state"] == "rolling_back"
    assert "server" not in r and not r.get("main_undone"), "шаг старта отметил шаг сервера без вызова"
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 1, "такт не откатил сервер"


def test_a_restart_between_the_start_step_and_the_tick_still_reverts_the_server(make):
    u = _two_server_steps(make)
    u.restart()
    u.st.start(after_listen=False)
    u.st.tick(JOB)
    assert _calls(u, "update.revert_ready") == 1 and _calls(u, "update.revert") == 1, "откат сервера не запущен"
    assert u.api.run().reason_main is None, "сервер признан не вернувшимся без попытки отката"


def test_a_busy_server_revert_is_one_call_per_tick_and_one_run_word(make):
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.refuse("update.revert", "busy", why="job")

    def rolling() -> int:
        return len([e for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "rolling_back"])
    before = rolling()
    _fail_second(u)
    assert _calls(u, "update.revert") == 1, "за такт откат сервера запущен не один раз"
    u.st.tick(JOB)
    u.st.tick(JOB)
    assert _calls(u, "update.revert") == 3
    assert rolling() - before == 1, "повтор отката сервера дополняет слово хода тем же"


def test_the_server_that_did_not_return_keeps_the_gateways_with_it(make):
    """Возвращать сервер некуда: он на выпуске хода, и вернуть шлюзы — разорвать парк. Итог сразу, шлюзам команд нет;
    «🔁 Повторить» — ход к этому же выпуску: новее ничего нет, а без него парк остался бы под удержанием."""
    u = _to_server_revert(make)
    u.p.host.answer("update.revert_ready", False)
    _fail_second(u)
    old = u.api.run()
    assert old.state == "rollback_failed" and old.revert_failed_main and old.revert_failed == []
    assert u.p.fleet.words("upd_revert") == [], "шлюзы возвращены, а сервер остался на новой версии"
    for _ in range(3):
        u.st.clock.shift(hours=1)
        u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [] and u.p.fleet.words("upd_commit") == []
    before = len(u.p.fleet.words("upd"))
    assert not u.api.plan().tag and u.api.fleet_retry() != old.id
    u.st.tick(JOB)
    (slot, cmd), = u.p.fleet.words("upd")[before:]
    assert slot == 2 and cmd["target"].endswith(NEWER), "повтор ведёт не отставший шлюз"
    upd_ack(u.st, slot, cmd, "done", version=NEWER)
    u.st.tick(JOB)
    u.st.tick(JOB)
    assert u.api.run().state == "done" and _calls(u, "update.commit") == 1
    assert sorted(s for s, _ in u.p.fleet.words("upd_commit")) == [1, 2], "удержание осталось у шлюза"

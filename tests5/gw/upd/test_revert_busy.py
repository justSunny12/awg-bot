"""Откат и занятость службы хоста: шлюз ждёт её свободы сам, одним сроком от слова сервера; отказ судится по классу —
«не начато, временно» и «есть ли на что вернуться — не узнать» возвращают в ожидание, «исход не узнан» судит факт,
прочее — «не вернулся» сразу. Пока откат не начат, серверу ответа нет; перезапуск агента ожидания не судит и срока не
продлевает; ожидание сторожа новым процессом принятый откат не задерживает.

Цена ошибки: откат приходит шлюзу ровно тогда, когда служба хоста занята фиксацией или заданиями сессии, — и секундная
занятость становится «шлюз не вернулся», откат всего парка — неудавшимся, а шлюз остаётся на отменённой версии; шлюз
отвечает «не вернулся», пока установщик его возвращает; занятый без конца шлюз не отвечает никогда.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.gw.upd import model as upd_model
from awgbot.agent.gw.upd import revert
from awgbot.agent.gw.upd import run as upd_run
from awgbot.agent.gw.upd.store import Store
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.model import BUSY_WAIT_S, Install
from awgbot.proto.errors import HostRefusal

from ._make import LINE, SERVER, STAND, TARGET_V, UPD_ID, UPD_ID2, applied, installed_as, restart, server_word

OTHER_ID = "8899aabb"
LOWER = "4.9.0"


def _refusal(code: str, why: str = "") -> HostRefused:
    return HostRefused(HostRefusal(op="update.revert", code=code, why=why, detail="",  # type: ignore[arg-type]
                                   path=""))


BUSY = _refusal("busy", "update")


def _answers(w, op: str, *results: object) -> None:
    """Ответы `updates.<op>` по порядку: исключение — отказ; последний остаётся."""
    queue = list(results)

    def answer(to=""):
        got = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(got, BaseException):
            raise got
        return got
    w.scene.updates.reset(op).answer_with(op, answer)


def _back(p, uid: str = UPD_ID2, to: str = LINE) -> None:
    p.word("upd_revert", server_word("upd_revert", {"id": uid, "to": "v" + to}))


def _once(p) -> None:
    """Один проход долгой задачи в потоке теста; паузы проходят сразу, часы стенда идут."""
    upd_run.once(p.api._ctx, p.stop)


def _cmd(w) -> dict:
    return Store(w.st.kernel, clock=w.st.base.clock).cmd()


def _calls(w, op: str) -> int:
    return len(w.scene.updates.calls_of(op))


def _polled(p, step: int = upd_model.BUSY_POLL_S) -> float:
    return sum(s for s in p.waiter.asked if s == step)


def _returning(caplog) -> int:
    """Строки самой попытки: ожидание и отказ пишет `_refused`."""
    return sum(1 for r in caplog.records if r.name == revert.log.name and r.funcName == "start")


def _new_process(w, version: str):
    installed_as(w.mp, w.scene, version)
    w.p = restart(w.st, w.scene, w.p)
    w.p.part.opened(SERVER)
    return w.p


# ── ожидание свободы ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("op, then", [("revert_ready", True), ("revert", None)])
def test_a_host_busy_for_a_moment_is_waited_out_and_the_gateway_returns(w, op, then):
    _answers(w, op, BUSY, then)
    _back(w.p)
    _once(w.p)
    assert w.scene.acks() == [], "секундная занятость ушла серверу ответом"
    assert _cmd(w)["state"] == "reverting" and _calls(w, op) == 2, "откат не повторён"
    _once(_new_process(w, LINE))
    assert w.scene.acks() == [(UPD_ID2, "reverted", "")]
    assert _cmd(w)["state"] == "reverted" and w.st.events.kinds() == []


@pytest.mark.parametrize("err", [_refusal("busy", "job"), _refusal("busy", "update"),
                                 _refusal("unavailable", "connect")])
def test_every_not_started_refusal_is_waited_out(w, err):
    _answers(w, "revert", err, None)
    _back(w.p)
    _once(w.p)
    assert _calls(w, "revert") == 2 and w.scene.acks() == []


def test_the_journal_says_the_version_is_being_returned_once_and_only_of_a_started_revert(w, caplog):
    caplog.set_level(logging.INFO, logger=revert.log.name)
    said = []
    _answers(w, "revert", BUSY, BUSY, None)
    w.mp.setattr(revert, "_refused", lambda *a, _was=revert._refused: said.append(_returning(caplog)) or _was(*a))
    _back(w.p)
    _once(w.p)
    assert said == [0, 0], "отказанная попытка записана возвратом"
    assert _calls(w, "revert") == 3 and _returning(caplog) == 1


def test_a_free_host_starts_the_revert_in_the_word_itself(w):
    _back(w.p)
    got = _cmd(w)
    assert _calls(w, "revert") == 1 and got["state"] == "reverting"
    assert "busy_at" not in got and got["proc"] and got["applied_at"], "начатый откат записан ждущим"


@pytest.mark.parametrize("busy, code", [(False, "busy"), (_refusal("unavailable", "connect"), "host")],
                         ids=["jobs", "not_read"])
def test_a_host_occupied_for_the_whole_term_is_an_outcome(w, busy, code):
    """Срок вышел — «не вернулся»: занят — `busy` без цели, занятость не прочиталась — `host`; повтор слова — тот же
    ответ без новой попытки."""
    _answers(w, "revert", BUSY)
    w.scene.jobs, w.scene.busy = [("lanlists",)] * 1000, [busy] * 1000
    _back(w.p)
    _once(w.p)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", code)]
    if code == "busy":
        assert not w.scene.ack_bodies()[-1]["why"].get("k"), "занятость службы хоста названа чужой командой"
    assert BUSY_WAIT_S <= _polled(w.p) <= BUSY_WAIT_S + upd_model.BUSY_POLL_S
    _back(w.p)
    _once(w.p)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", code)] * 2 and _calls(w, "revert") == 1


def test_a_revert_refused_again_and_again_ends_with_the_term_of_the_first_refusal(w):
    """Занятость не видна чтением, а сам откат каждый раз отвечает «занято»: срок один на все попытки."""
    _answers(w, "revert", *[BUSY] * (2 * BUSY_WAIT_S // upd_model.BUSY_POLL_S), AssertionError("ждёт без срока"))
    _back(w.p)
    _once(w.p)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", "busy")]
    assert BUSY_WAIT_S <= _polled(w.p) <= BUSY_WAIT_S + upd_model.BUSY_POLL_S


def test_the_word_and_the_long_task_start_one_revert(w):
    """Обе попытки проверили источник; начинает та, что первой сняла отметку «не начат»."""
    _answers(w, "revert", BUSY, None)
    _back(w.p)
    ctx, cmd = w.p.api._ctx, _cmd(w)

    def ready(to=""):
        w.scene.updates.reset("revert_ready").answer("revert_ready", True)
        revert.start(ctx, cmd)                            # вторая попытка успела целиком, пока первая проверяла
        return True
    w.scene.updates.reset("revert_ready").answer_with("revert_ready", ready)
    assert revert.start(ctx, cmd) is None
    assert _calls(w, "revert") == 2, "откат запущен дважды"   # отказ «занято» и один принятый


def test_the_source_is_checked_only_before_an_attempt(w):
    """Проверка источника — запуск процесса: на каждом опросе занятости её нет."""
    _answers(w, "revert", BUSY, None)
    w.scene.jobs = [("lanlists",)] * 6
    _back(w.p)
    _once(w.p)
    assert _polled(w.p) == 6 * upd_model.BUSY_POLL_S and w.scene.acks() == []
    assert _calls(w, "revert_ready") == _calls(w, "revert") == 2


# ── исход не узнан ───────────────────────────────────────────────────────────

UNSURE = [_refusal("timeout"), _refusal("unavailable", "closed")]


@pytest.mark.parametrize("err", UNSURE)
def test_an_unknown_outcome_is_judged_by_the_new_process(w, err):
    _answers(w, "revert", err)
    _back(w.p)
    assert w.scene.acks() == [] and _cmd(w)["state"] == "reverting", "исход не узнан, а сказано «не вернулся»"
    _once(_new_process(w, LINE))
    assert w.scene.acks() == [(UPD_ID2, "reverted", "")] and _calls(w, "revert") == 1


@pytest.mark.parametrize("err", UNSURE)
def test_an_unknown_outcome_without_an_installer_ends_without_a_new_session(w, err):
    _answers(w, "revert", err)
    _back(w.p)
    _once(w.p)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", "revert")]
    assert _polled(w.p) >= upd_run.SPAWN_GRACE_S, "«не вернулся» раньше, чем установщик успел бы пойти"
    assert _calls(w, "revert") == 1


# ── есть ли на что вернуться ─────────────────────────────────────────────────

@pytest.mark.parametrize("err", [_refusal("unavailable", "connect"), *UNSURE])
def test_a_source_not_read_is_waited_out(w, err):
    _answers(w, "revert_ready", err, True)
    _back(w.p)
    assert w.scene.acks() == [] and _calls(w, "revert") == 0
    _once(w.p)
    assert _calls(w, "revert") == 1 and w.scene.acks() == []


@pytest.mark.parametrize("op", ["revert_ready", "revert"])
def test_any_other_refusal_is_the_outcome_at_once(w, op):
    _answers(w, op, _refusal("failed", "spawn"))
    _back(w.p)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", "host")]


# ── перезапуск агента посреди ожидания ───────────────────────────────────────

def test_a_restart_while_waiting_goes_on_waiting(w):
    _answers(w, "revert", BUSY, None)
    _back(w.p)
    p2 = _new_process(w, STAND)
    w.scene.jobs = [("lanlists",)] * 2
    _once(p2)
    assert w.scene.acks() == [], "новый процесс рассудил неначатый откат"
    assert _calls(w, "revert") == 2


def test_a_restart_on_the_version_of_the_return_is_reverted_without_a_revert(w):
    """Пока шлюз ждал, прежнюю версию вернул сторож."""
    _answers(w, "revert", BUSY)
    _back(w.p)
    _once(_new_process(w, LINE))
    assert w.scene.acks() == [(UPD_ID2, "reverted", "")] and _calls(w, "revert") == 1
    assert "busy_at" not in _cmd(w)


def test_a_restart_does_not_prolong_the_term(w):
    _answers(w, "revert", BUSY)
    _back(w.p)
    w.st.clock.shift(minutes=9)
    p2 = _new_process(w, STAND)
    w.scene.jobs = [("lanlists",)] * 1000
    _once(p2)
    assert w.scene.acks() == [(UPD_ID2, "revert_failed", "busy")]
    assert _polled(p2) <= 60 + upd_model.BUSY_POLL_S, "перезапуск начал срок заново"


# ── откат своей команды под взведённым сторожем ──────────────────────────────

def test_a_revert_of_the_own_step_does_not_wait_for_the_guard(w):
    """Новый процесс ждёт снятия сторожа, откат приходит тем же номером, служба хоста занята: ответов о шаге нет,
    откат начинается, как только она свободна, а не по снятии сторожа."""
    applied(w.st, w.scene, w.p)
    told = len(w.scene.acks())
    p2, polls = _new_process(w, TARGET_V), []
    _answers(w, "revert", BUSY, None)

    def install() -> Install:
        polls.append(1)
        if len(polls) == 1:
            _back(p2, UPD_ID, STAND)
        return Install(busy=len(polls) <= 3, guard=True, jobs=())
    w.scene.updates.reset("install").answer_with("install", install)
    _once(p2)
    assert w.scene.acks()[told:] == [], "итог шага сказан поверх принятого отката"
    assert _calls(w, "revert") == 2 and _cmd(w)["revert_to"] == "v" + STAND
    assert sum(p2.waiter.asked) < BUSY_WAIT_S, "принятый откат простоял за ожиданием сторожа"


# ── слова сервера, пока откат ждёт ───────────────────────────────────────────

def test_another_number_while_waiting_is_busy_and_the_own_revert_goes_on(w):
    _answers(w, "revert", BUSY, None)
    _back(w.p)
    _back(w.p, OTHER_ID)
    assert w.scene.acks() == [(OTHER_ID, "revert_failed", "busy")]
    assert w.scene.ack_bodies()[-1]["why"]["k"] == _cmd(w)["target"]
    _once(w.p)
    assert _calls(w, "revert") == 2 and _cmd(w)["id"] == UPD_ID2


def test_the_same_word_again_while_waiting_changes_nothing(w):
    _answers(w, "revert", BUSY)
    _back(w.p)
    before = _cmd(w)
    w.st.clock.shift(minutes=5)
    _back(w.p)
    assert w.scene.acks() == [] and _calls(w, "revert") == 1, "повтор слова начал вторую попытку"
    assert _cmd(w) == before, "повтор слова сдвинул срок"


def test_another_version_while_waiting_takes_over_with_its_own_term(w):
    _answers(w, "revert", BUSY)
    _back(w.p)
    first = _cmd(w)
    w.st.clock.shift(minutes=5)
    _back(w.p, to=LOWER)
    got = _cmd(w)
    assert (got["state"], got["revert_to"]) == ("reverting", "v" + LOWER)
    assert got["busy_at"] == first["busy_at"] + 300 and w.scene.acks() == []

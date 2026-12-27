"""Ступень шлюза и занятость службы хоста: установщик и задания ждутся одним сроком, отказ установки судится по
классу — «не начато, временно» возвращает в то же ожидание, «исход не узнан» ничего не отвечает серверу, пока
не узнан факт.

Цена ошибки: ступень уходит поверх идущего задания службы хоста (развёртывание обвязки обрывается установкой);
гонка «проверили — свободно, отдали — занято» отвечает серверу неудачей и откатывает весь набор; срок, на который
служба хоста не ответила, становится «служба хоста отказала», а установщик в это время ставит выпуск.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.upd import run as upd_run
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.gw.upd import model as upd_model
from awgbot.agent.updates import model as updates_model
from awgbot.proto.errors import HostRefusal

from ._make import UPD_ID, applied, upd_word


def _terminal(w):
    return lambda: any(a[1] not in ("accepted",) for a in w.scene.acks(UPD_ID))


def _refusal(code: str, why: str = "") -> HostRefused:
    return HostRefused(HostRefusal(op="update.apply", code=code, why=why, detail="", path=""))  # type: ignore[arg-type]


def _apply_answers(w, *errors: BaseException | None) -> None:
    """Ответы `updates.apply` по порядку: исключение — отказ, `None` — принято; последний остаётся."""
    queue = list(errors)

    def answer(target, hold=""):
        err = queue.pop(0) if len(queue) > 1 else queue[0]
        w.scene._seen(None)
        if err is not None:
            raise err
        w.scene.taken()
    w.scene.updates.reset("apply").answer_with("apply", answer)


def test_running_host_jobs_hold_the_step_until_they_end(w):
    w.scene.jobs = [("routeprov",), ("routeprov",)]
    applied(w.st, w.scene, w.p)
    w.p.halt()
    assert len(w.scene.applies()) == 1
    assert upd_model.BUSY_POLL_S in w.p.waiter.asked, "задания службы хоста не ждали опросом"
    assert all(a[1] != "refused" for a in w.scene.acks(UPD_ID))


def test_host_jobs_for_the_whole_term_are_refused_busy_without_an_install(w):
    w.scene.jobs = [("lanlists",)] * 1000
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "задания ждали без конца"
    w.p.halt()
    assert w.scene.applies() == [], "ступень ушла поверх идущего задания"
    assert w.scene.acks(UPD_ID)[-1][1:] == ("refused", "busy")


@pytest.mark.parametrize("err", [_refusal("busy", "job"), _refusal("busy", "update"),
                                 _refusal("unavailable", "connect")])
def test_a_not_started_refusal_of_the_install_goes_back_to_waiting(w, err):
    """Гонка с проверкой: установка отказала «не начато, временно» — команда снова ждёт, затем ставится; серверу
    неудачи не ушло."""
    _apply_answers(w, err, None)
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: len(w.scene.applies()) == 2), "после «занято» ступень не повторена"
    w.p.halt()
    assert [a[1] for a in w.scene.acks(UPD_ID)] == ["accepted"], "гонка с проверкой ушла серверу неудачей"
    assert w.p.api.state().state == "applying"


def test_a_busy_install_for_the_whole_term_is_refused_busy(w):
    _apply_answers(w, _refusal("busy", "job"))
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "занятость установки ждали без конца"
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("refused", "busy")
    polls = [s for s in w.p.waiter.asked if s == upd_model.BUSY_POLL_S]
    assert sum(polls) <= updates_model.BUSY_WAIT_S + upd_model.BUSY_POLL_S, "ждали дольше общего срока"


@pytest.mark.parametrize("err", [_refusal("timeout"), _refusal("unavailable", "io"), _refusal("unavailable", "closed")])
def test_an_unknown_outcome_is_not_a_host_failure_and_is_judged_by_the_fact(w, err):
    """Исход не узнан: серверу не уходит `failed{host}`; установщик не пошёл (свободен после окна запуска) — задача
    сама отвечает «не встала», не дожидаясь сессии."""
    _apply_answers(w, err)
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "исход не узнан — команда осталась без ответа"
    w.p.halt()
    acks = w.scene.acks(UPD_ID)
    assert all(a[2] != "host" for a in acks), "исход не узнан превратился в «служба хоста отказала»"
    assert acks[-1][1:] == ("failed", "not_applied")
    waited = sum(s for s in w.p.waiter.asked if s == upd_model.BUSY_POLL_S)
    assert waited >= upd_run.SPAWN_GRACE_S, "«не встала» сказано раньше окна запуска установщика"


def test_an_unknown_outcome_waits_while_the_installer_runs(w):
    """Исход не узнан, установщик жив — ответа нет (он остановит процесс, итог скажет новый), и только ступень
    дольше `APPLY_MAX_S` признаётся не вставшей."""
    at: list[int] = []

    def answer(target, hold=""):
        at.append(len(w.p.waiter.asked))
        w.scene.busy = [True] * 1000                     # установщик пошёл и держит замок
        w.scene._seen(None)
        raise _refusal("timeout")
    w.scene.updates.reset("apply").answer_with("apply", answer)
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "ступень без итога дольше срока установки"
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("failed", "not_applied")
    waited = sum(s for s in w.p.waiter.asked[at[0]:] if s == upd_model.BUSY_POLL_S)
    assert waited >= upd_run.APPLY_MAX_S - upd_model.BUSY_POLL_S, "при живом установщике итог сказан раньше срока"


def test_an_installer_that_gave_up_before_the_restart_is_answered_without_a_session(w):
    """Установщик принял ступень и отказал в первой половине: агент не перезапущен, сессия жива — серверу «не встала»
    сразу после окна запуска, а не молчание до его срока."""
    w.scene.gave_up = True
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "отказавший установщик оставил команду без ответа"
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("failed", "not_applied")


def test_a_long_download_does_not_eat_the_term_of_the_installer(w):
    """Архив качался дольше окна запуска: установщик ещё не взял замок — «не встала» откатила бы весь парк."""
    def answer(target, hold=""):
        w.scene.clock.shift(seconds=upd_run.SPAWN_GRACE_S + 30)
    w.scene.updates.reset("apply").answer_with("apply", answer)
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("failed", "not_applied")
    waited = sum(s for s in w.p.waiter.asked if s == upd_model.BUSY_POLL_S)
    assert waited >= upd_run.SPAWN_GRACE_S, "загрузка архива засчитана в окно запуска установщика"

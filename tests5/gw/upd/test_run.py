"""Долгая задача `gw.upd.run`: пауза перед установкой, «установщик занят» — опрос до срока, установка с целью
команды, отказ установки — ответом с кодом и событием.

Цена ошибки: шлюзы одного сервера стартуют установку разом; установка поверх идущей у службы хоста; «не узнать,
занят ли установщик» считается «свободен»; ступень на пути к цели объявлена «обновился»; сервер не узнаёт кода
неудачи и показывает «неизвестно».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.upd import model as upd_model
from awgbot.agent.updates import model as updates_model
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import reasons
from awgbot.proto.errors import ApiError, HostRefusal

from ._make import DIGEST, FAILED, TARGET_V, UPD_ID, applied, bare, upd_word


def _terminal(w):
    return lambda: any(a[1] not in ("accepted",) for a in w.scene.acks(UPD_ID))


def test_the_install_gets_the_target_the_hold_and_the_goal_of_the_command(w):
    applied(w.st, w.scene, w.p)
    w.p.halt()
    calls = w.scene.applies()
    assert len(calls) == 1
    got = calls[0]
    assert bare(got["target"].tag) == TARGET_V and got["target"].sha256 == DIGEST
    assert got["hold"] == UPD_ID, "шаг набора не держит прежнее до фиксации"
    assert bare(str(got["goal"])) == TARGET_V, "цель команды не передана — ступень объявилась бы «обновился»"


def test_a_command_without_hold_installs_without_hold(w):
    applied(w.st, w.scene, w.p, hold=False)
    w.p.halt()
    assert w.scene.applies()[0]["hold"] == ""


def test_the_install_starts_after_a_pause_inside_the_term(w):
    """Пауза перед установкой: шлюзы одного сервера не стартуют разом."""
    applied(w.st, w.scene, w.p)
    w.p.halt()
    lo, hi = upd_model.START_DELAY_S
    assert any(lo <= s <= hi for s in w.p.waiter.asked), f"паузы перед установкой нет: {w.p.waiter.asked}"


def test_a_busy_installer_is_polled_until_the_term_and_then_refused_busy(w):
    w.scene.busy = [True] * 1000
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "занятый установщик ждали без конца"
    w.p.halt()
    assert w.scene.applies() == [], "установка поверх идущей у службы хоста"
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1] in ("refused", "failed") and last[2] == "busy"
    polls = [s for s in w.p.waiter.asked if s == updates_model.BUSY_POLL_S]
    assert polls, f"опроса раз в {updates_model.BUSY_POLL_S} с не было: {w.p.waiter.asked}"
    assert sum(polls) <= updates_model.BUSY_WAIT_S + updates_model.BUSY_POLL_S, "ждали занятый установщик дольше срока"


def test_a_busy_installer_that_frees_up_gets_the_install(w):
    w.scene.busy = [True, True]
    applied(w.st, w.scene, w.p)
    w.p.halt()
    assert len(w.scene.applies()) == 1


def test_an_unknown_installer_state_is_not_free(w):
    """«Не узнать, занят ли» — отказ службы хоста, а не «свободен»: установка не начинается."""
    w.scene.busy = [HostRefused(HostRefusal(op="update.state", code="unavailable", why="connect",
                                            detail="DUMMY"))] * 1000                          # type: ignore[arg-type]
    w.p.word("upd", upd_word())
    w.p.until(_terminal(w))
    w.p.halt()
    assert w.scene.applies() == [], "неузнанная занятость принята за «свободен»"


def test_a_failed_install_is_answered_with_the_wire_code_and_told_once(w):
    w.scene.apply_error = ApiError("failed", {"why": "fetch_failed"})
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w))
    w.p.halt()
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1] == "failed" and last[2] == "fetch" and last[2] in reasons.CODES["upd"]
    got = w.p.api.state()
    assert (got.state, got.why) == ("failed", "fetch")
    ev = w.st.events.of(FAILED)
    assert [e.variant for e in ev] == ["fleet"] and ev[0].fields.get("reason") == "fetch"
    assert bare(str(ev[0].fields.get("version"))) == TARGET_V


def test_an_unexpected_install_failure_is_failed_at_once_with_the_reason_install(w):
    """Сбой установщика сверх его отказов не оставляет команду «ставится» до следующей сессии канала: сразу
    `failed{install}` серверу и одно событие человеку."""
    w.scene.apply_error = RuntimeError("DUMMY installer crashed")
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w)), "команда осталась «ставится»"
    w.p.halt()
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1:] == ("failed", "install"), last
    got = w.p.api.state()
    assert (got.state, got.why) == ("failed", "install")
    ev = w.st.events.of(FAILED)
    assert [e.variant for e in ev] == ["fleet"] and ev[0].fields.get("reason") == "install"


def test_a_failed_catch_up_is_told_as_a_catch_up(w):
    w.scene.apply_error = ApiError("failed", {"why": "fetch_failed"})
    w.p.word("upd", upd_word(why="catchup", tries=1))
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert [e.variant for e in w.st.events.of(FAILED)] in (["retry"], ["final"])
    assert w.p.api.state().cause in ("retry", "final")


def test_an_older_target_refused_by_the_install_is_older(w):
    w.scene.apply_error = ApiError("failed", {"why": "older", "installed": "5.0.1", "target": TARGET_V})
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("refused", "older")


def test_the_failure_event_carries_the_state_of_the_command(w):
    """Поле `state` события — по каталогу: состояние команды (не выполнено, откатилось, отказано)."""
    w.scene.apply_error = ApiError("failed", {"why": "fetch_failed"})
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert [e.fields.get("state") for e in w.st.events.of(FAILED)] == ["failed"]


@pytest.mark.parametrize(("tries", "cause"), [(0, "retry"), (upd_model.RETRY_STEPS - 1, "retry"),
                                               (upd_model.RETRY_STEPS, "final")])
def test_a_catch_up_is_retry_while_the_server_has_retries_and_then_final(w, tries, cause):
    """У сервера три повтора догона (30 мин, 2 ч, 6 ч, как в 4.2.0): прошлых неудач меньше — «повторит», иначе —
    «повторов больше не будет»."""
    w.scene.apply_error = ApiError("failed", {"why": "fetch_failed"})
    w.p.word("upd", upd_word(why="catchup", tries=tries))
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert [e.variant for e in w.st.events.of(FAILED)] == [cause]
    assert w.p.api.state().cause == cause


def test_the_installed_version_is_the_one_updates_names(w):
    """Установленная версия ответа и прежняя версия команды — `updates.installed()`, а не своя поставка."""
    w.scene.version = "5.0.0"
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.ack_bodies()))
    w.p.halt()
    assert w.scene.ack_bodies()[0]["version"] == "5.0.0" and bare(w.p.api.state().prev) == "5.0.0"

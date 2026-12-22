"""Итог шага вперёд и откат тем же номером. Команда, цель которой уже стоит, отвечает `done` без установки и только
после снятия сторожа; откат того же номера, принятый, пока шлюз ждёт сторожа или качает архив, итог шага отменяет —
ни `done`, ни `failed` поверх него не пишется, ответ отката даёт новый процесс.

Цена ошибки: запись отката затёрта итогом шага — установщик возвращает прежнюю версию, а шлюз показывает «готово» на
версии, с которой ушёл, и «вернулся» серверу не говорит; сервер ждёт срока и пишет администратору «шлюз не вернулся».
"""
from __future__ import annotations

from awgbot.agent.gw.upd import run as upd_run
from awgbot.agent.gw.upd.store import Store
from awgbot.agent.updates.model import Install
from awgbot.proto.errors import ApiError

from ._make import LINE, SERVER, STAND, UPD_ID, installed_as, restart, server_word, upd_word


def _cmd(w) -> dict:
    return Store(w.st.kernel, clock=w.st.base.clock).cmd()


def _once(w, p) -> None:
    """Один проход долгой задачи в потоке теста: порядок «опрос — слово сервера — итог» без гонки."""
    upd_run.once(p.api._ctx, p.stop)


def _revert(p) -> None:
    p.word("upd_revert", server_word("upd_revert", {"id": UPD_ID, "to": "v" + LINE}))


def test_a_command_already_at_the_target_is_done_without_an_install(w):
    w.p.word("upd", upd_word(target="v" + STAND))
    _once(w, w.p)
    assert w.scene.acks(UPD_ID) == [(UPD_ID, "done", "")]
    assert w.scene.applies() == [] and w.st.events.kinds() == []


def test_a_command_already_at_the_target_is_done_only_after_the_guard_is_off(w):
    w.scene.guard = [True, True, True, False]
    w.p.word("upd", upd_word(target="v" + STAND))
    _once(w, w.p)
    trail = w.scene.trail
    assert trail[-2:] == ["guard:False", "ack:done"] and "guard:True" in trail, \
        f"«готово» при взведённом стороже: {trail}"


def test_a_revert_taken_while_waiting_for_the_guard_is_not_overwritten_by_done(w):
    polls = []

    def install() -> Install:
        polls.append(1)
        if len(polls) == 2:                               # первый опрос сторожа (до него — проверка свободы)
            _revert(w.p)
        return Install(busy=False, guard=len(polls) <= 2, jobs=())
    w.scene.updates.reset("install").answer_with("install", install)
    w.p.word("upd", upd_word(target="v" + STAND))
    _once(w, w.p)
    assert w.scene.acks(UPD_ID) == [], "итог шага сказан поверх принятого отката"
    assert _cmd(w)["state"] == "reverting"
    assert len(w.scene.updates.calls_of("revert")) == 1
    installed_as(w.mp, w.scene, LINE)
    p2 = restart(w.st, w.scene, w.p)
    p2.part.opened(SERVER)
    _once(w, p2)
    assert w.scene.acks(UPD_ID) == [(UPD_ID, "reverted", "")]
    assert (_cmd(w)["state"], _cmd(w)["revert_to"]) == ("reverted", "v" + LINE)
    assert w.st.events.kinds() == []


def test_a_revert_taken_right_after_the_last_poll_is_not_overwritten_by_done(w):
    """Сторож снят, установщик свободен — опрос кончился, а откат пришёл раньше, чем записан итог шага."""
    polls = []

    def install() -> Install:
        polls.append(1)
        if len(polls) == 3:
            _revert(w.p)
        return Install(busy=False, guard=len(polls) == 2, jobs=())
    w.scene.updates.reset("install").answer_with("install", install)
    w.p.word("upd", upd_word(target="v" + STAND))
    _once(w, w.p)
    assert len(polls) == 3 and w.scene.acks(UPD_ID) == [] and _cmd(w)["state"] == "reverting"


def test_a_revert_taken_while_downloading_is_not_overwritten_by_the_failure(w):
    def apply(target, hold=""):
        _revert(w.p)
        raise ApiError("failed", {"why": "fetch_failed"})
    w.scene.updates.reset("apply").answer_with("apply", apply)
    w.p.word("upd", upd_word())
    _once(w, w.p)
    assert [a[1] for a in w.scene.acks(UPD_ID)] == ["accepted"], "неудача шага сказана поверх принятого отката"
    assert _cmd(w)["state"] == "reverting" and len(w.scene.updates.calls_of("revert")) == 1
    assert w.st.events.kinds() == []

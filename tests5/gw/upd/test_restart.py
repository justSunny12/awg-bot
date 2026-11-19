"""Новый процесс после установки доводит команду при открытии сессии: «готово» только после снятия сторожа, откат
сторожем, «не применилось»; повтор той же команды после итога не ставит вторую установку.

Цена ошибки: «готово» до подтверждения жизни — сервер фиксирует набор, а сторож откатит шлюз через минуты; откат
сторожем потерян — набор считает шлюз обновлённым; шлюз на прежней версии говорит «готово».
"""
from __future__ import annotations

from awgbot.agent.updates.model import Rolled

from ._make import SERVER, STAND, TARGET_V, UPD_ID, applied, installed_as, restart, upd_word


def _new_process(w, version):
    applied(w.st, w.scene, w.p)
    installed_as(w.mp, w.scene, version)
    return restart(w.st, w.scene, w.p)


def test_the_new_version_tells_done_when_the_session_opens(w):
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    assert w.scene.acks(UPD_ID)[-1][:2] == (UPD_ID, "done"), "итог не ушёл серверу при открытии сессии"
    assert w.scene.ack_bodies()[-1]["version"] == TARGET_V
    assert p2.api.state().state == "done"
    p2.halt()


def test_no_done_while_the_guard_is_up(w):
    """Новая версия ещё не подтвердила жизнь (сторож взведён): «готово» — рано."""
    w.scene.guard = True
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    assert "done" not in [a[1] for a in w.scene.acks(UPD_ID)], "«готово» до снятия сторожа"
    p2.halt()


def test_a_rollback_by_the_guard_is_told_as_rolled_back(w):
    w.scene.rolled = Rolled(version=TARGET_V, prev=STAND, minutes=10, at=w.st.clock.moment())
    p2 = _new_process(w, STAND)
    p2.part.opened(SERVER)
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1:] == ("rolled_back", "silent"), last
    assert p2.api.state().state == "rolled_back"
    p2.halt()


def test_still_on_the_previous_version_is_not_applied(w):
    p2 = _new_process(w, STAND)
    p2.part.opened(SERVER)
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1:] == ("failed", "not_applied"), last
    p2.halt()


def test_the_same_command_after_done_gets_done_and_no_second_install(w):
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    p2.word("upd", upd_word())
    p2.run()
    p2.halt()
    assert w.scene.acks(UPD_ID)[-1][1] == "done" and len(w.scene.applies()) == 1

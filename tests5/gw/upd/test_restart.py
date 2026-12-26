"""Новый процесс после установки доводит команду при открытии сессии: «готово» только после снятия сторожа, откат
сторожем, «не применилось»; повтор той же команды после итога не ставит вторую установку.

Цена ошибки: «готово» до подтверждения жизни — сервер фиксирует набор, а сторож откатит шлюз через минуты; откат
сторожем потерян — набор считает шлюз обновлённым; шлюз на прежней версии говорит «готово».
"""
from __future__ import annotations

from awgbot.agent.updates.model import GuardMinutes, Rolled
from awgbot.proto.types import Max

from ._make import SERVER, STAND, TARGET_V, UPD_ID, applied, installed_as, restart, upd_word


def _new_process(w, version):
    applied(w.st, w.scene, w.p)
    installed_as(w.mp, w.scene, version)
    return restart(w.st, w.scene, w.p)


def _told(w, p2, state):
    return p2.until(lambda: w.scene.acks(UPD_ID)[-1][1] == state)


def test_the_new_version_tells_done_when_the_session_opens(w):
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    assert _told(w, p2, "done"), "итог не ушёл серверу при открытии сессии"
    assert w.scene.acks(UPD_ID)[-1][:2] == (UPD_ID, "done"), "итог не ушёл серверу при открытии сессии"
    assert w.scene.ack_bodies()[-1]["version"] == TARGET_V
    assert p2.api.state().state == "done"
    p2.halt()


def test_no_done_while_the_guard_is_up(w):
    """Новая версия ещё не подтвердила жизнь (сторож взведён): «готово» — рано."""
    p2 = _new_process(w, TARGET_V)
    w.scene.guard = [True, True, True, False]
    w.scene.trail.clear()
    p2.part.opened(SERVER)
    assert _told(w, p2, "done"), "сторож снят, а «готово» не ушло"
    p2.halt()
    trail = w.scene.trail
    assert trail.count("guard:True") == 3 and trail.index("ack:done") > trail.index("guard:False"), \
        f"«готово» до снятия сторожа: {trail}"


def test_a_guard_that_never_drops_gets_no_done(w):
    """Окно сторожа вышло, а сторож взведён: «готово» — ложь (сторож вот-вот откатит), ответа нет вовсе."""
    w.scene.guard = True
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    window = 60 * next(m.n for m in GuardMinutes.__metadata__ if isinstance(m, Max))     # самое длинное окно
    assert p2.until(lambda: sum(p2.waiter.asked) >= window), "окно сторожа не выждано"
    p2.halt()
    assert "done" not in [a[1] for a in w.scene.acks(UPD_ID)], "«готово» при взведённом стороже"
    assert p2.api.state().state == "applying"


def test_a_rollback_by_the_guard_is_told_as_rolled_back(w):
    w.scene.rolled = Rolled(version=TARGET_V, prev=STAND, minutes=10, at=w.st.clock.moment())
    p2 = _new_process(w, STAND)
    p2.part.opened(SERVER)
    assert _told(w, p2, "rolled_back")
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1:] == ("rolled_back", "silent"), last
    assert p2.api.state().state == "rolled_back"
    p2.halt()


def test_still_on_the_previous_version_is_not_applied(w):
    """Новый процесс на прежней версии без метки отката — «откатилось, не применилось» (как в 4.2.0)."""
    p2 = _new_process(w, STAND)
    p2.part.opened(SERVER)
    assert _told(w, p2, "rolled_back")
    last = w.scene.acks(UPD_ID)[-1]
    assert last[1:] == ("rolled_back", "not_applied"), last
    p2.halt()


def test_the_same_command_after_done_gets_done_and_no_second_install(w):
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    assert _told(w, p2, "done")
    p2.word("upd", upd_word())
    p2.run()
    p2.halt()
    assert w.scene.acks(UPD_ID)[-1][1] == "done" and len(w.scene.applies()) == 1


def test_a_stale_rollback_mark_does_not_turn_a_standing_step_into_a_rollback(w):
    """Метка прежнего отката осталась лежать: ступень стоит и сторож снят — это «готово», иначе сервер откатил бы весь
    набор с исправного шлюза."""
    w.scene.rolled = Rolled(version=TARGET_V, prev=STAND, minutes=10, at=w.st.clock.moment())
    p2 = _new_process(w, TARGET_V)
    p2.part.opened(SERVER)
    assert _told(w, p2, "done"), w.scene.acks(UPD_ID)
    p2.halt()
    assert w.scene.rolled is None, "метка осталась ждать следующей ступени"

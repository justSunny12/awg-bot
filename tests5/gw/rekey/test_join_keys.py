"""Ключи после кода сопряжения (`link_next{auto: join, box}`): без вопроса, конфиг — из ящика порта `JoinSide`,
остатки прошлой смены вытесняются, очередь ответов прошлому серверу — прочь.

Цена ошибки: смена ключей после кода нового подключения получает отказ «идёт другая смена ключей» от брошенной
прошлой смены — терминал стоит на «ставлю постоянные ключи», через час подключение истекает; ответы прошлому
серверу уходят новому первыми словами; вопрос человека снят молча.
"""
from __future__ import annotations

import threading

from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.agent.gw.rekey.store import PREV
from awgbot.agent.gw.rekey.store import Store as RekeyStore

from ._make import (K_NEW2, NEW, NEW2, RID, RID2, SERVER, SUPERSEDED, STANDING, next_word, sealed_box, server_word,
                    switched)


def _join_keys(w, rid=RID2, text=NEW2):
    w.scene.join_conf = text
    box = sealed_box(text)
    w.p.word("link_next", next_word(rid, text, auto="join", box=box))
    return box


def test_the_keys_after_the_code_go_without_a_question_through_the_join_side(w):
    box = _join_keys(w)
    assert w.scene.join.calls_of("open") == [{"box": box}], "ящик не отдан исполнителю сессии сопряжения"
    assert w.scene.acks() == [(RID2, "ready", "")] and w.scene.asked() == []
    rk = w.p.api.state()
    assert (rk.phase, rk.auto) == ("ready", "join")


def test_the_keys_after_the_code_leave_the_queue_to_the_join_command(w):
    """Ответы прошлому серверу снимает одно место — новая команда подключения (`gw.join.begin`) раньше ключей; второй
    сброс здесь стёр бы ответы, поставленные уже новому серверу."""
    _join_keys(w)
    assert w.scene.channel.calls_of("queue_drop") == [], "очередь ответов снята второй раз — ключами после кода"


def test_an_ordinary_change_keeps_the_queue(w):
    w.p.word("link_next", next_word())
    w.p.answer(True)
    assert w.scene.channel.calls_of("queue_drop") == []


def test_a_box_that_does_not_open_is_declined_and_the_queue_stays(w):
    w.scene.join_conf = None
    w.p.word("link_next", next_word(RID2, NEW2, auto="join", box=sealed_box(NEW2)))
    assert w.scene.acks() == [(RID2, "declined", "conf")]
    assert w.p.api.state() is None and w.scene.channel.calls_of("queue_drop") == []


def test_the_join_keys_switch_with_the_joining_mark(w):
    _join_keys(w)
    w.p.word("link_go", server_word("link_go", {"id": RID2}))
    assert len(w.scene.switches) == 1
    assert w.scene.switches[0][1] is True, "переключение сопряжения без пометки joining — проверка окружения юнита"
    assert w.scene.switched_keys()[0].priv == K_NEW2


def test_the_join_keys_displace_an_abandoned_switch(w):
    switched(w.st, w.p)
    _join_keys(w)
    assert w.scene.acks(RID2) == [(RID2, "ready", "")], "брошенная смена заблокировала новое подключение"
    rk = w.p.api.state()
    assert (rk.phase, rk.auto) == ("ready", "join")
    assert w.p.api.busy() is True, "готовая к переключению смена — обновляться нельзя"


def test_the_join_keys_displace_an_abandoned_search_and_the_search_stops(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.p.api.state().phase == "back"
    _join_keys(w)
    before = len(w.scene.switches)
    w.scene.alive = False
    for _ in range(60):
        w.st.clock.shift(seconds=60)
        w.p.tick()
    assert len(w.scene.switches) == before, "поиск прошлой смены перекладывает линк поверх нового подключения"


def test_a_hanging_question_is_superseded_by_the_join_keys_not_silently(w):
    w.p.word("link_next", next_word(RID, NEW))
    _join_keys(w)
    assert [e.kind for e in w.st.events.emitted] == [SUPERSEDED], "вопрос человека снят молча"
    assert w.scene.acks(RID2) == [(RID2, "ready", "")]
    assert w.p.question() is None


def _join_switched(w):
    _join_keys(w)
    w.p.word("link_go", server_word("link_go", {"id": RID2}))


def test_the_join_keys_fixed_on_the_new_keys_tell_the_join_side_in_the_same_transaction(w):
    """Закрепление после кода сопряжения — факт порта в транзакции снятия перехода, а не запись со своим сроком по
    часам: выключение на сутки или шаг часов назад его не теряют."""
    _join_switched(w)
    w.p.part.opened(SERVER)
    assert w.scene.join.calls_of("fixed") == [{}], "сопряжению не сказано, что ключи закреплены"
    assert w.scene.fixed_in_tx == [True], "факт фиксации записан вне транзакции снятия перехода"
    assert w.p.api.state() is None and w.p.api.busy() is False, "после фиксации осталась запись перехода"
    assert w.scene.said("link_done") == [{"id": RID2, "ok": True, "keys": "new"}]
    assert w.st.events.emitted == [], "смена без вопроса сказала человеку итог"
    w.p.part.opened(SERVER)
    assert len(w.scene.said("link_done")) == 1 and len(w.scene.join.calls_of("fixed")) == 1


def test_the_fixing_takes_the_pairing_lock_before_the_database(w):
    """Новая команда подключения держит замок сопряжения и пишет в базу ровно в момент фиксации прошлого сопряжения:
    оба доходят до коммита. Фиксация, взявшая замок записи базы раньше замка сопряжения, держала бы новую команду до
    срока ожидания базы — та падала бы с уже переставленным линком."""
    _join_switched(w)
    lock = threading.Lock()
    w.scene.join_lock = lock
    errors: list[BaseException] = []
    rk = RekeyStore(w.st.kernel, clock=w.st.clock)

    def command() -> None:
        with lock:
            if not w.scene.at_fixed.wait(10):
                errors.append(TimeoutError("фиксация не дошла до порта"))
                return
            try:
                with w.st.kernel.tx(owner="gw.rekey"):
                    rk.put_text(PREV, "DUMMY new command")
            except BaseException as e:                     # noqa: BLE001 — итог потока сверяет тест
                errors.append(e)

    def fixing() -> None:
        try:
            w.p.part.opened(SERVER)
        except BaseException as e:                         # noqa: BLE001 — итог потока сверяет тест
            errors.append(e)

    threads = [threading.Thread(target=command), threading.Thread(target=fixing)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [], errors
    assert w.scene.join.calls_of("fixed") == [{}] and w.p.api.state() is None


def test_a_failed_write_of_the_join_side_keeps_the_change_of_keys(w):
    """Одна фиксация: исполнитель порта не записал — переход не снят (ни фазы сопряжения, ни снятия), итог серверу
    не ушёл; следующая сессия фиксирует снова."""
    _join_switched(w)
    w.scene.fixed_error = RuntimeError("DUMMY write refused")
    try:
        w.p.part.opened(SERVER)
    except RuntimeError:
        pass
    rk = w.p.api.state()
    assert rk is not None and rk.phase == "switched", "переход снят без факта фиксации у сопряжения"
    assert w.scene.said("link_done") == []
    w.scene.fixed_error = None
    w.p.part.opened(SERVER)
    assert w.p.api.state() is None and len(w.scene.join.calls_of("fixed")) == 2
    assert w.scene.said("link_done") == [{"id": RID2, "ok": True, "keys": "new"}]


def test_the_join_keys_fixed_on_the_old_keys_leave_nothing(w):
    _join_switched(w)
    w.scene.live = STANDING
    w.p.part.opened(SERVER)
    assert w.p.api.state() is None
    assert w.scene.join.calls_of("fixed") == [], "возврат на прежние ключи сказан сопряжению как фиксация"
    assert w.scene.said("link_done") == [{"id": RID2, "ok": False, "keys": "old"}]


def test_an_ordinary_change_fixed_does_not_tell_the_join_side(w):
    switched(w.st, w.p)
    w.p.part.opened(SERVER)
    assert w.p.api.state() is None and w.scene.join.calls_of("fixed") == []

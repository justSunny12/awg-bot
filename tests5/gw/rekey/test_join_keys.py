"""Ключи после кода сопряжения (`link_next{auto: join, box}`): без вопроса, конфиг — из ящика порта `JoinSide`,
остатки прошлой смены вытесняются, очередь ответов прошлому серверу — прочь.

Цена ошибки: смена ключей после кода нового подключения получает отказ «идёт другая смена ключей» от брошенной
прошлой смены — терминал стоит на «ставлю постоянные ключи», через час подключение истекает; ответы прошлому
серверу уходят новому первыми словами; вопрос человека снят молча.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import (K_NEW2, NEW, NEW2, RID, RID2, SUPERSEDED, next_word, sealed_box, server_word, switched)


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


def test_the_keys_after_the_code_drop_the_answers_queued_for_the_previous_server(w):
    _join_keys(w)
    assert len(w.scene.channel.calls_of("queue_drop")) == 1, "ответы прошлому серверу уйдут новому первыми словами"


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
    assert w.p.api.busy() is False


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

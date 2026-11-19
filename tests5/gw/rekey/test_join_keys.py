"""Ключи после кода сопряжения (`link_next{auto: join, box}`): без вопроса, конфиг — из ящика порта `JoinSide`,
остатки прошлой смены вытесняются, очередь ответов прошлому серверу — прочь.

Цена ошибки: смена ключей после кода нового подключения получает отказ «идёт другая смена ключей» от брошенной
прошлой смены — терминал стоит на «ставлю постоянные ключи», через час подключение истекает; ответы прошлому
серверу уходят новому первыми словами; вопрос человека снят молча.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import model as rekey_model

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


def test_the_join_keys_fixed_on_the_new_keys_leave_the_fixed_mark(w):
    """Полную обвязку после сопряжения ставит `gw.join` по записи `fixed`: без неё «не начата» и «закреплена» неотличимы
    (обе — `None`), и обвязка встала бы на ключах токена или не встала вовсе."""
    _join_switched(w)
    w.p.part.opened(SERVER)
    rk = w.p.api.state()
    assert rk is not None and (rk.phase, rk.auto, rk.since) == ("fixed", "join", w.st.clock.moment())
    assert w.p.api.busy() is False
    assert w.scene.said("link_done") == [{"id": RID2, "ok": True, "keys": "new"}]
    assert w.st.events.emitted == [], "смена без вопроса сказала человеку итог"
    w.p.part.opened(SERVER)
    assert len(w.scene.said("link_done")) == 1


def test_the_join_keys_fixed_on_the_old_keys_leave_nothing(w):
    _join_switched(w)
    w.scene.live = STANDING
    w.p.part.opened(SERVER)
    assert w.p.api.state() is None
    assert w.scene.said("link_done") == [{"id": RID2, "ok": False, "keys": "old"}]


def test_the_fixed_mark_lives_a_day_and_gives_way_to_a_new_change(w):
    _join_switched(w)
    w.p.part.opened(SERVER)
    w.st.clock.shift(seconds=rekey_model.FIXED_KEEP_S - 60)
    w.p.tick()
    assert w.p.api.state().phase == "fixed"
    w.p.word("link_next", next_word(RID, NEW))
    assert w.p.api.state().phase == "asked", "запись закреплённой смены заслонила новое приглашение"
    assert w.scene.acks(RID) == [(RID, "asked", "")]


def test_the_fixed_mark_is_gone_after_a_day(w):
    _join_switched(w)
    w.p.part.opened(SERVER)
    w.st.clock.shift(seconds=rekey_model.FIXED_KEEP_S + 60)
    w.p.tick()
    assert w.p.api.state() is None and len(w.scene.switches) == 1, "снятие записи тронуло линк"

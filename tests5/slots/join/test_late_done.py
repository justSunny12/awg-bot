"""Поздний `join_done`: запись заявки уже снята (сроком «нет итога» сутки), а шлюз всё же дошёл.

Цена ошибки: шлюз ставил обвязку дольше суток и дошёл — человек этого не узнаёт никогда; либо слово чужой заявки
закрывает заявку, которая сейчас идёт.
"""
from __future__ import annotations

from awgbot.agent.slots.join import _accept

from ._make import Session, fields, first_of

JOIN = "0123456789abcdef"


def test_a_late_join_done_is_answered_and_told_once(w):
    gw = w.slot(1)
    live = Session(w, gw, 1)
    live.send(gw.hello())
    got = live.send(gw.word("join_done", {"id": JOIN}))
    assert first_of(got, "join_done_ok").body["id"] == JOIN, "поздний `join_done` без ответа"
    got = live.send(gw.word("join_done", {"id": JOIN}))
    assert first_of(got, "join_done_ok").body["id"] == JOIN
    told = w.events("slots").of("evt_gateway_installed")
    assert [fields(e)["slot"] for e in told] == [1], "«шлюз настроен» — не один раз"


def test_join_done_of_another_join_does_not_end_the_open_one(w):
    w.slot(1)
    j = w.issue("replace", 1).join
    ctx = w.built.api._ctx
    _accept.done(ctx, ctx.parts.join._mem, 1, JOIN)
    assert w.slots.join(1) is not None and w.slots.join(1).id == j.id, "чужое слово закрыло идущую заявку"
    assert w.events("slots").of("evt_gateway_installed") == []

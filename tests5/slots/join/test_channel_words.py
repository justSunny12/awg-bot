"""Слова части сопряжения и смены ключей через канал (как в 4.2.0): отказ, код и секреты заявки идут только в
живую сессию сопряжения — нет её, обычной сессии слота они не достаются; переключение ключей закрывает только
сессии на прежних ключах.

Цена ошибки: шлюз прежней установки в обычной сессии получает отказ чужой заявки и рвёт свою связь; шлюз, успевший
прийти новым ключом, теряет сессию вместе с прежней.
"""
from __future__ import annotations

from .._pipe import wait
from ._make import Session


def test_the_refusal_of_a_join_does_not_go_to_the_ordinary_session(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    j = w.issue("replace", 1).join
    s.read()
    with w.acts():
        w.slots.join_cancel(1, j.id)
    assert "join_refused" not in [x.kind for x in s.read()], "отказ заявки ушёл в обычную сессию слота"


def _channel(w):
    return w.built.api._ctx.parts.channel


def test_dropping_by_key_keeps_a_session_on_another_key(w):
    """Закрыть сессии на прежних ключах (`drop(slot, key)`): сессия с другим ключом канала остаётся."""
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    assert wait(lambda: w.slots.channel_alive(1))
    key = _channel(w).session_key(1)
    _channel(w).drop(1, b"\x00" * len(key))
    assert w.slots.channel_alive(1) and not s.conn.closed, "закрыта сессия на ключе, которого не называли"
    _channel(w).drop(1, key)
    assert wait(lambda: s.conn.closed), "сессия на названном ключе осталась"

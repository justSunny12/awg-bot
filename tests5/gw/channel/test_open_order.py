"""Открытие сессии: слова, которые обязаны дойти, и снимок целиком встают в очередь раньше, чем сессию видно
(`state().online`, `send`, `snapshot_put`), — снимок, положенный, пока сессию открывают, идёт после них дельтой.

Цена ошибки: коммит `role` сам будит такт снимка монитора; его снимок, пришедшийся на открытие, уходил раньше ответа
на документ (сервер видит прежние отпечатки и повторяет доставку вслепую), а следом шёл второй снимок целиком.
"""
from __future__ import annotations

import threading

from awgbot.agent.gw.channel import inbound, session
from tests5.wire.gwchan import _make as words

from ._make import MARK, WAIT_S, snap, wait


def _ack(gen: int) -> dict:
    return {**words.body("cfg_ack"), "gen": gen}


def _rest(msg) -> dict:
    return {k: v for k, v in msg.body.items() if k != "rev"}


def test_a_snapshot_put_once_the_session_is_seen_goes_after_the_opening_words_as_a_delta(ch, monkeypatch):
    # поток отправки сессии не запускается, пока тест не положил снимок и метку: сессия уже видна, а в провод
    # ещё ничего не ушло — то самое окно, в которое попадает такт монитора
    go = threading.Event()
    start = session.Sess.start

    def held_start(self) -> None:
        go.wait(WAIT_S)
        start(self)
    monkeypatch.setattr(session.Sess, "start", held_start)
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.snapshot_put(snap(egress_ok=True))
    s = ch.accept()
    s.hello()
    s.role()
    try:
        assert wait(lambda: ch.api.state().online), "шлюз не открыл сессию после role"
        assert ch.api.snapshot_put(snap(egress_ok=False)) is True
        assert ch.api.send(MARK, {}) is True
    finally:
        go.set()
    got = s.drain(MARK)
    assert [m.kind for m in got] == ["cfg_ack", "snap", "delta"], [m.kind for m in got]
    assert got[1].body["rev"] == 1 and got[1].body["egress_ok"] is True, got[1].body
    assert _rest(got[2]) == {"egress_ok": False} and got[2].body["rev"] == 2, got[2].body


def test_a_snapshot_put_after_the_role_commit_but_before_the_session_is_seen_is_the_opening_one(ch, monkeypatch):
    # снимок монитора между коммитом `role` и публикацией сессии: сессии ещё нет — он только запомнен, и снимок
    # открытия уходит уже с ним, один и целиком
    role = inbound.Inbound._role
    put: list[bool] = []

    def role_then_snapshot(self, body, *, opened: bool = False):
        server = role(self, body, opened=opened)
        if opened:
            put.append(ch.api.snapshot_put(snap(egress_ok=False)))
        return server
    monkeypatch.setattr(inbound.Inbound, "_role", role_then_snapshot)
    ch.run()
    ch.api.queue("cfg_ack", _ack(1))
    ch.api.snapshot_put(snap(egress_ok=True))
    ch.open()
    assert put == [False], "снимок до публикации сессии «ушёл»"
    got = ch.mark()
    assert [m.kind for m in got] == ["cfg_ack", "snap"], [m.kind for m in got]
    assert got[1].body["rev"] == 1 and got[1].body["egress_ok"] is False, got[1].body

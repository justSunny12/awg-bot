"""Открытие сессии: слова, которые обязаны дойти, и снимок целиком встают в очередь раньше, чем сессию видно
(`state().online`, `send`, `snapshot_put`), — снимок, положенный, пока сессию открывают, идёт после них дельтой.

Цена ошибки: коммит `role` сам будит такт снимка монитора; его снимок, пришедшийся на открытие, уходил раньше ответа
на документ (сервер видит прежние отпечатки и повторяет доставку вслепую), а следом шёл второй снимок целиком.
"""
from __future__ import annotations

import threading

from awgbot.agent.gw.channel import inbound, push, session
from tests5.wire.gwchan import _make as words

from ._make import FACT_S, MARK, WAIT_S, snap, wait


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


class _Broken(RuntimeError):
    pass


def test_a_snapshot_failure_while_the_opening_words_are_queued_keeps_the_session_and_frees_the_locks(ch, monkeypatch):
    """Сбой снимка не рвёт сессию: снимок открытия не собрался под замками открытия — сессия опубликована и читает,
    частям сказано об открытии (о закрытии — нет), задача жива, замки отпущены (следующий снимок не ждёт и уходит
    целиком — в этой сессии снимка ещё не было)."""
    ch.scene.part("p")
    real = push.snapshot
    failed: list[bool] = []

    def broken_once(ctx, sess, *, full: bool, endpoint: str) -> bool:
        if not failed:
            failed.append(full)
            raise _Broken("снимок не собран")
        return real(ctx, sess, full=full, endpoint=endpoint)
    monkeypatch.setattr(push, "snapshot", broken_once)
    ch.run()
    ch.api.snapshot_put(snap(egress_ok=True))
    ch.open()
    assert failed == [True], failed
    assert ch.runner.thread.is_alive() and ch.runner.error is None, ch.runner.error
    assert [e[1] for e in ch.scene.entries("opened")] == ["p"] and ch.scene.entries("closed") == [], ch.scene.journal
    assert [m.kind for m in ch.mark()] == [], "снимок открытия ушёл, хотя не собрался"
    put: list[bool] = []
    t = threading.Thread(target=lambda: put.append(ch.api.snapshot_put(snap(egress_ok=False))), daemon=True)
    t.start()
    t.join(FACT_S)
    assert not t.is_alive() and put == [True], "снимок после сбоя открытия ждёт замка или не ушёл"
    got = ch.mark()
    assert [m.kind for m in got] == ["snap"], [m.kind for m in got]
    assert got[0].body["rev"] == 1 and got[0].body["egress_ok"] is False, got[0].body
    assert ch.api.state().online is True


def test_the_opening_barrier_fails_when_the_connection_ends_before_the_gateway_reads_again(ch):
    # обрыв, пока части отвечают на открытие: барьер `Ch.open` не принимает конец соединения за «шлюз в чтении»
    entered, go = threading.Event(), threading.Event()

    def held_open(server) -> None:
        entered.set()
        go.wait(WAIT_S)
    ch.scene.part("p", on_open=held_open)
    errors: list[BaseException] = []

    def opening() -> None:
        try:
            ch.open()
        except BaseException as e:                # noqa: BLE001 — исход барьера — предмет теста
            errors.append(e)
    t = threading.Thread(target=opening, daemon=True)
    t.start()
    try:
        assert entered.wait(WAIT_S), "часть не получила открытия"
        ch.net.links[0].peer.close()
        t.join(WAIT_S)
    finally:
        go.set()
    assert not t.is_alive(), "барьер открытия не вернулся после обрыва"
    assert len(errors) == 1 and isinstance(errors[0], AssertionError), errors
    assert str(errors[0]).startswith("шлюз не дошёл до чтения"), errors[0]

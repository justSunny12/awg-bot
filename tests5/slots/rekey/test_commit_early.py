"""Переключение стороны сервера — не раньше `COMMIT_DELAY_S` от своего `link_go`, даже если такт разбудил ждущий
повод (повтор после сбоя) раньше отложенной просьбы.

Цена ошибки: сервер переключается раньше, чем `link_go` дошёл до шлюза по линку, — сессия на прежних ключах
закрыта до того, как шлюз узнал о переходе.
"""
from __future__ import annotations

from .test_session import _offered, first_of, link_name, link_steps

COMMIT = ("link.slot_rekey", "commit")
JOB = "slots.rekey_commit"


def test_an_early_tick_waits_for_the_delay_and_asks_for_the_rest(w):
    gw, s, started, nxt = _offered(w)
    got = s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    assert first_of(got, "link_go").body["id"] == nxt.body["id"]
    sched = w.sched("slots")
    w.clock.shift(seconds=1)
    sched.tick(JOB)                                      # ждущий повод разбудил такт раньше срока
    assert COMMIT not in link_steps(w, link_name(1)), "переключился раньше срока от link_go"
    assert sched.pending == {JOB: (1, 0)}, "оставшийся срок не попрошен"
    w.clock.shift(seconds=1)
    sched.tick(JOB)
    assert COMMIT in link_steps(w, link_name(1)), "в срок не переключился"
    assert s.conn.closed

"""Вид коммитов живости канала: «был на связи» живой сессии — счётчики; открытие и закрытие сессии — данные.

Цена ошибки: отметка живой сессии раз в две минуты будит шесть тактов сервера (сверка файервола, маршрутизация,
обновление флота, копия) — в покое втрое больше ходов, чем нужно; открытие или закрытие сессии счётчиками —
такты, которые ждут «шлюз на связи», его не видят.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit

from ._make import until


def _watch(w) -> list[Commit]:
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    return got


def _slots(got: list[Commit]) -> list[str]:
    return [c.kind for c in got if "slots" in c.owners]


def test_the_last_contact_of_a_live_session_is_a_counters_commit(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    w.clock.shift(minutes=10)
    w.live(1)
    got = _watch(w)
    for _ in range(4):
        w.tick("slots.liveness")
    assert until(lambda: w.slots.channel(1).seen_at is not None)
    assert _slots(got) and set(_slots(got)) == {COUNTERS}, [(c.kind, sorted(c.owners)) for c in got]


def test_opening_and_closing_a_session_are_data_commits(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    got = _watch(w)
    conn, _ = w.session(1)
    assert until(lambda: w.slots.channel_alive(1))
    assert DATA in _slots(got), [(c.kind, sorted(c.owners)) for c in got]
    got.clear()
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    assert until(lambda: DATA in _slots(got)), [(c.kind, sorted(c.owners)) for c in got]

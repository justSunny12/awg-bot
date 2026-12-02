"""Вид коммитов истории слота: своя запись — «счётчики»; в транзакции, где писали данные, — «данные»."""
from __future__ import annotations

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit

from ._make import two


def test_the_history_of_a_slot_is_a_counters_commit_and_does_not_turn_a_data_transaction(make):
    w = two(make)
    store = w.rt._core.store
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    store.slot_put(1, up=store.slot(1).up + 5)
    conn = w.kernel.conn()
    conn.execute("CREATE TEMP TABLE t(x)")
    with w.kernel.tx(immediate=True, owner="slots"):
        conn.execute("INSERT INTO temp.t VALUES (1)")
        store.slot_put(1, up=store.slot(1).up + 5)
    assert [c.kind for c in got] == [COUNTERS, DATA], [(c.kind, sorted(c.owners)) for c in got]

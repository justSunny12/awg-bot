"""Вид коммитов учёта трафика: опрос — «счётчики» (иначе такты, ждущие данных, крутились бы с каждым опросом);
перенос расхода внутри ухода устройства — «данные» транзакции ухода, а не «счётчики».
"""
from __future__ import annotations

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit


def test_a_poll_is_a_counters_commit(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 600, 200)
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    w.poll()
    mine = [c.kind for c in got if "traffic" in c.owners]
    assert mine and set(mine) == {COUNTERS}, mine


def test_a_merge_inside_a_data_transaction_leaves_it_data(w):
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    w.use(a, 300)
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    conn = w.kernel.conn()
    conn.execute("CREATE TEMP TABLE t(x)")
    with w.kernel.tx(immediate=True, owner="devices"):
        conn.execute("INSERT INTO temp.t VALUES (1)")          # запись ухода устройства — данные
        w.traffic.merge(a, b)
    assert [c.kind for c in got] == [DATA], "перенос расхода сделал транзакцию ухода счётчиками"

"""Файл журнала WAL базы агента (`kernel/db.py`): после контрольной точки он не длиннее предела.

Цена ошибки: sqlite переиспользует файл журнала, не укорачивая его, — рядом с базой в сотни килобайт навсегда остаётся
файл в мегабайты (после большого коммита — и в десятки), и место на карте хоста он держит до перезапуска агента.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from awgbot.agent.kernel.db import WAL_LIMIT, Kernel

BIG = 3 * WAL_LIMIT


@pytest.fixture
def k(tmp_path):
    kernel = Kernel(tmp_path / "a.db")
    with kernel.tx() as cur:
        cur.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v BLOB)")
    yield kernel
    kernel.close()


def _wal(k: Kernel) -> int:
    return Path(k.path + "-wal").stat().st_size


def _put(k: Kernel, size: int) -> None:
    with k.tx() as cur:
        cur.execute("INSERT INTO t (v) VALUES (zeroblob(?))", (size,))


def _checkpoint(k: Kernel) -> None:
    busy, _log, _done = k.conn().execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
    assert not busy


def test_the_journal_file_is_cut_to_the_limit_after_a_checkpoint(k):
    assert WAL_LIMIT <= 1_000_000
    k.conn().execute("PRAGMA wal_autocheckpoint = 0")        # точку ставит тест: до неё файл обязан быть велик
    _put(k, BIG)
    assert _wal(k) > BIG, "коммит не раздул журнал — проверять нечего"
    _checkpoint(k)
    _put(k, 1)
    assert _wal(k) <= WAL_LIMIT
    assert [r[0] for r in k.conn().execute("SELECT length(v) FROM t ORDER BY id")] == [BIG, 1]


def test_any_connection_cuts_the_journal(k):
    """Предел в файле базы не хранится: журнал начинает заново коммит любого потока."""
    k.conn().execute("PRAGMA wal_autocheckpoint = 0")
    _put(k, BIG)
    _checkpoint(k)
    other = threading.Thread(target=_put, args=(k, 1))
    other.start()
    other.join()
    assert _wal(k) <= WAL_LIMIT

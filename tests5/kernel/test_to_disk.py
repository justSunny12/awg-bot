"""Операция ядра «на диск» (`Kernel.to_disk`): всё зафиксированное — на диск до слова, которое обещает записанное.

Цена ошибки: шлюз ответил кандидату «эпоха записана», питание пропало, и после загрузки он под прежней эпохой говорит
лидеру «вижу» — два сервера с правом записи разом. Сам сброс на диск тест не видит; он держит то, на чём сброс стоит:
коммит с кадром в журнале WAL, прошедший под `synchronous = FULL`, и возврат к `NORMAL` при любом исходе.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.kit.db import kernel_db


def _kernel(tmp_path: Path):
    kernel = kernel_db(tmp_path / "k.db")
    with kernel.tx(immediate=True) as cur:
        cur.execute("CREATE TABLE probe_t (x INTEGER)")
        cur.execute("INSERT INTO probe_t VALUES (1)")
    return kernel


def _sync(kernel) -> int:
    return int(kernel.conn().execute("PRAGMA synchronous").fetchone()[0])


def test_to_disk_commits_a_frame_under_full_and_returns_to_normal(tmp_path):
    kernel = _kernel(tmp_path)
    wal = Path(kernel.path + "-wal")
    size, version = wal.stat().st_size, kernel.conn().execute("PRAGMA user_version").fetchone()[0]
    seen: list[object] = []
    kernel.on_commit(seen.append)
    commits = kernel.commits
    said: list[str] = []
    kernel.conn().set_trace_callback(said.append)
    kernel.to_disk()
    kernel.conn().set_trace_callback(None)
    assert wal.stat().st_size > size, "коммит без кадра журнал не синхронизирует"
    full, commit, normal = (next(i for i, s in enumerate(said) if s.startswith(head))
                            for head in ("PRAGMA synchronous = FULL", "COMMIT", "PRAGMA synchronous = NORMAL"))
    assert full < commit < normal
    assert _sync(kernel) == 1, "после операции — снова NORMAL"
    assert kernel.conn().execute("PRAGMA user_version").fetchone()[0] == version
    assert kernel.commits == commits and not seen, "данных не меняла — подписчиков коммита не будит"
    assert kernel.conn().execute("SELECT COUNT(*) FROM probe_t").fetchone()[0] == 1


def test_to_disk_inside_a_transaction_is_refused(tmp_path):
    kernel = _kernel(tmp_path)
    with kernel.tx(immediate=True) as cur:
        cur.execute("INSERT INTO probe_t VALUES (2)")
        with pytest.raises(RuntimeError):
            kernel.to_disk()
    assert _sync(kernel) == 1
    assert kernel.conn().execute("SELECT COUNT(*) FROM probe_t").fetchone()[0] == 2, "отказ транзакцию не сорвал"


def test_to_disk_returns_to_normal_when_the_lock_is_not_taken(tmp_path):
    """Замок записи занят другим соединением дольше ожидания — отказ; уровень сохранности потока — прежний."""
    import sqlite3

    kernel = _kernel(tmp_path)
    other = sqlite3.connect(kernel.path, timeout=0.05)
    other.execute("BEGIN IMMEDIATE")
    try:
        kernel.conn().execute("PRAGMA busy_timeout = 50")
        with pytest.raises(sqlite3.OperationalError):
            kernel.to_disk()
    finally:
        other.rollback()
        other.close()
    assert _sync(kernel) == 1
    kernel.to_disk()

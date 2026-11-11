"""Ядро агента: чтение-снимок.

Пачка чтений одного экрана обязана видеть одну базу: без снимка половина
запросов читает до чужой записи, половина — после. А запись под снимком — либо
тихий коммит мимо правил, либо пропажа вместе со снимком; поэтому она — ошибка,
и не коммитится ни в одном сочетании с транзакцией.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from awgbot.agent.kernel.db import DATA, Kernel
from awgbot.agent.kernel.errors import SnapshotWriteError

pytestmark = pytest.mark.unit

WAIT = 10


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    k.conn().execute("CREATE TABLE t (k TEXT PRIMARY KEY, v TEXT)")
    k.conn().execute("INSERT INTO t VALUES ('base', '0')")
    k.conn().commit()
    yield k
    k.close()


@pytest.fixture
def seen(kernel):
    kinds: list[str] = []
    kernel.on_commit(kinds.append)
    return kinds


def _committed(kernel) -> dict[str, str]:
    other = sqlite3.connect(kernel.path, timeout=0)
    try:
        return dict(other.execute("SELECT k, v FROM t"))
    finally:
        other.close()


def _read(kernel) -> dict[str, str]:
    return {r["k"]: r["v"] for r in kernel.conn().execute("SELECT k, v FROM t")}


def _put(conn, k: str, v: str = "1") -> None:
    conn.execute("INSERT INTO t (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, v))


def test_a_snapshot_is_a_runtime_error_for_the_writer():
    assert issubclass(SnapshotWriteError, RuntimeError)


def test_the_reader_sees_the_base_as_it_was_on_entry_while_another_thread_writes(kernel):
    """Писатель коммитит между входом в снимок и ПЕРВЫМ запросом читателя, потом
    ещё раз между запросами: читатель оба раза видит состояние на вход."""
    entered, wrote, again, done = (threading.Event() for _ in range(4))
    views: list[dict[str, str]] = []
    fail: list[BaseException] = []

    def reader():
        try:
            with kernel.snapshot():
                entered.set()
                assert wrote.wait(WAIT)
                views.append(_read(kernel))
                again.set()
                assert done.wait(WAIT)
                views.append(_read(kernel))
            views.append(_read(kernel))
        except BaseException as e:                      # noqa: BLE001
            fail.append(e)
            entered.set()
            again.set()

    t = threading.Thread(target=reader)
    t.start()
    try:
        assert entered.wait(WAIT)
        with kernel.tx() as cur:                          # писателя снимок не держит
            _put(cur, "base", "1")
            _put(cur, "new")
        wrote.set()
        assert again.wait(WAIT)
        with kernel.tx() as cur:
            _put(cur, "base", "2")
        done.set()
    finally:
        wrote.set()
        done.set()
        t.join(WAIT)
    assert not fail, fail
    assert views[0] == {"base": "0"}, "читатель увидел запись, сделанную после входа в снимок"
    assert views[1] == {"base": "0"}, "снимок сдвинулся между запросами"
    assert views[2] == {"base": "2", "new": "1"}, "после снимка читатель остался на старом состоянии"


def test_a_snapshot_costs_no_commit_and_holds_nothing_after(kernel, seen):
    conn = kernel.conn()
    with kernel.snapshot():
        assert conn.in_transaction
        assert kernel.conn() is conn
        _read(kernel)
    assert not conn.in_transaction
    assert kernel.commits == 0 and seen == []
    with kernel.tx() as cur:                              # поток свободен: это внешний уровень, он коммитит
        _put(cur, "a")
    assert kernel.commits == 1 and _committed(kernel)["a"] == "1"


def test_a_snapshot_in_a_snapshot_is_the_same_snapshot(kernel):
    with kernel.snapshot():
        with kernel.snapshot():
            other = sqlite3.connect(kernel.path, timeout=0)
            _put(other, "base", "9")
            other.commit()
            other.close()
        assert kernel.conn().in_transaction, "внутренний снимок закрыл внешний"
        assert _read(kernel) == {"base": "0"}
    assert _read(kernel) == {"base": "9"}


# ── запись под снимком ──────────────────────────────────────────────────────

def test_a_write_under_a_snapshot_is_an_error_and_never_commits(kernel, seen):
    with pytest.raises(SnapshotWriteError):
        with kernel.snapshot():
            _put(kernel.conn(), "sneak")
    assert "sneak" not in _committed(kernel)
    assert kernel.commits == 0 and seen == []
    assert not kernel.conn().in_transaction
    with kernel.tx() as cur:
        _put(cur, "after")
    assert _committed(kernel) == {"base": "0", "after": "1"}, "запись под снимком всплыла следующим коммитом"


def test_a_transaction_inside_a_snapshot_may_only_read(kernel, seen):
    with kernel.snapshot():
        with kernel.tx() as cur:
            assert cur.execute("SELECT v FROM t WHERE k = 'base'").fetchone()[0] == "0"
        assert kernel.conn().in_transaction, "читающая транзакция закрыла снимок"
    assert kernel.commits == 0 and seen == []


def test_a_writing_transaction_inside_a_snapshot_fails_where_it_ends(kernel, seen):
    reached = []
    with pytest.raises(SnapshotWriteError):
        with kernel.snapshot():
            with kernel.tx() as cur:
                _put(cur, "sneak")
            reached.append("после транзакции")
    assert reached == [], "ошибка поднята не на выходе из пишущей транзакции"
    assert "sneak" not in _committed(kernel) and kernel.commits == 0 and seen == []


def test_a_swallowed_error_does_not_let_the_write_through(kernel, seen):
    with pytest.raises(SnapshotWriteError):
        with kernel.snapshot():
            try:
                with kernel.tx() as cur:
                    _put(cur, "sneak")
            except SnapshotWriteError:
                pass
    assert "sneak" not in _committed(kernel) and kernel.commits == 0 and seen == []


def test_asking_for_the_write_lock_inside_a_snapshot_fails_at_once(kernel):
    with kernel.snapshot():
        with pytest.raises(SnapshotWriteError):
            with kernel.tx(immediate=True):
                pytest.fail("тело транзакции исполнилось")
        assert _read(kernel) == {"base": "0"}             # снимок цел
    with kernel.tx(immediate=True) as cur:
        _put(cur, "a")
    assert kernel.commits == 1


def test_a_snapshot_refuses_to_start_over_a_pending_write(kernel):
    """Запись мимо tx() ещё не закоммичена: откат снимка унёс бы и её."""
    _put(kernel.conn(), "raw")
    with pytest.raises(SnapshotWriteError):
        with kernel.snapshot():
            pytest.fail("снимок начался")
    with kernel.tx():
        pass
    assert _committed(kernel)["raw"] == "1", "отказ снимка потерял чужую запись"


def test_a_failure_inside_a_snapshot_frees_the_thread(kernel):
    with pytest.raises(ValueError):
        with kernel.snapshot():
            _read(kernel)
            raise ValueError("тест")
    assert not kernel.conn().in_transaction
    with kernel.tx() as cur:
        _put(cur, "a")
    assert kernel.commits == 1


def test_the_original_failure_wins_over_the_write_error(kernel):
    with pytest.raises(ValueError):
        with kernel.snapshot():
            _put(kernel.conn(), "sneak")
            raise ValueError("тест")
    assert "sneak" not in _committed(kernel)


# ── снимок внутри транзакции ────────────────────────────────────────────────

def test_a_snapshot_inside_a_transaction_sees_what_she_wrote(kernel, seen):
    with kernel.tx() as cur:
        _put(cur, "mine")
        with kernel.snapshot():
            assert _read(kernel) == {"base": "0", "mine": "1"}
        _put(cur, "later")                                # снимок кончился — транзакция пишет дальше
    assert _committed(kernel) == {"base": "0", "mine": "1", "later": "1"}
    assert kernel.commits == 1 and seen == [DATA]


def test_a_snapshot_inside_a_transaction_that_has_not_written_is_still_a_snapshot(kernel, seen):
    with kernel.tx() as cur:
        with kernel.snapshot():
            other = sqlite3.connect(kernel.path, timeout=0)
            _put(other, "base", "9")
            other.commit()
            other.close()
            assert _read(kernel) == {"base": "0"}
        assert not kernel.conn().in_transaction, "снимок оставил транзакции открытое чтение"
        assert cur.execute("SELECT v FROM t WHERE k = 'base'").fetchone()[0] == "9"
    assert kernel.commits == 0 and seen == [], "читавшая транзакция закоммитила из-за снимка"


def test_a_snapshot_inside_an_immediate_transaction_keeps_her_lock(kernel, seen):
    with kernel.tx(immediate=True) as cur:
        with kernel.snapshot():
            _read(kernel)
        assert kernel.conn().in_transaction, "снимок отпустил замок записи транзакции"
    assert kernel.commits == 0 and seen == []
    with kernel.tx(immediate=True) as cur:
        with kernel.snapshot():
            _read(kernel)
        _put(cur, "a")
    assert kernel.commits == 1 and seen == [DATA]


def test_a_write_under_a_snapshot_inside_a_transaction_fails_the_transaction(kernel, seen):
    with pytest.raises(SnapshotWriteError):
        with kernel.tx() as cur:
            _put(cur, "mine")
            with kernel.snapshot():
                _put(cur, "sneak")
    assert _committed(kernel) == {"base": "0"}
    assert kernel.commits == 0 and seen == []


def test_a_swallowed_error_inside_a_transaction_loses_only_the_write_under_the_snapshot(kernel):
    with kernel.tx() as cur:
        _put(cur, "mine")
        try:
            with kernel.snapshot():
                _put(cur, "sneak")
        except SnapshotWriteError:
            pass
        assert _read(kernel) == {"base": "0", "mine": "1"}
    assert _committed(kernel) == {"base": "0", "mine": "1"}


# ── close() посреди снимка ──────────────────────────────────────────────────

def test_close_in_the_same_thread_closes_the_connection_when_the_snapshot_ends(kernel):
    with kernel.snapshot():
        conn = kernel.conn()
        kernel.close()
        assert kernel.conn() is conn
        assert _read(kernel) == {"base": "0"}
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert _read(kernel) == {"base": "0"}

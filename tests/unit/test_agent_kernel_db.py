"""Ядро агента: соединение на поток и транзакции.

Каждое свойство транзакции здесь — чья-то прошлая поломка: коммит на пустом
такте стоил fsync и сброса кэшей на каждом опросе; отказ замка оставлял поток
«внутри транзакции» навсегда; закрытие чужого соединения роняло процесс. Тесты
держат их на самом ядре, без прежнего слоя поверх.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from awgbot.agent.kernel.db import BUSY_TIMEOUT_MS, COUNTERS, DATA, Kernel

pytestmark = pytest.mark.unit

WAIT = 10                                               # потолок ожидания события — только чтобы провал не висел


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    k.conn().execute("CREATE TABLE t (k TEXT PRIMARY KEY, v TEXT)")
    yield k
    k.close()


@pytest.fixture
def seen(kernel):
    kinds: list[str] = []
    kernel.on_commit(kinds.append)
    return kinds


def _rows(kernel) -> dict[str, str]:
    """Что закоммичено — глазами постороннего соединения."""
    other = sqlite3.connect(kernel.path, timeout=0)
    try:
        return dict(other.execute("SELECT k, v FROM t"))
    finally:
        other.close()


def _put(cur_or_conn, k: str, v: str = "1") -> None:
    cur_or_conn.execute("INSERT INTO t (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, v))


def _in_thread(fn) -> None:
    box: list[BaseException] = []

    def run():
        try:
            fn()
        except BaseException as e:                      # noqa: BLE001 — провал потока поднимаем в тесте
            box.append(e)
    t = threading.Thread(target=run)
    t.start()
    t.join(WAIT)
    assert not t.is_alive(), "поток не закончил"
    if box:
        raise box[0]


# ── соединение ──────────────────────────────────────────────────────────────

def test_the_connection_belongs_to_the_thread_and_carries_the_pragmas(kernel):
    mine = kernel.conn()
    assert kernel.conn() is mine
    theirs: list[sqlite3.Connection] = []
    _in_thread(lambda: theirs.append(kernel.conn()))
    assert theirs[0] is not mine, "одно соединение на два потока"
    assert mine.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert mine.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert mine.execute("PRAGMA synchronous").fetchone()[0] == 1
    assert mine.execute("PRAGMA busy_timeout").fetchone()[0] == 50
    assert mine.row_factory is sqlite3.Row


def test_the_lock_wait_is_five_seconds_unless_asked_otherwise(tmp_path):
    k = Kernel(tmp_path / "d.db")
    try:
        assert BUSY_TIMEOUT_MS == 5000
        assert k.conn().execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        k.close()


def test_connect_hooks_run_once_per_connection_and_again_only_after_rehook(tmp_path):
    """«Рано» (схемы ещё нет) не повторяется на каждом запросе; после слова
    «схема готова» доустанавливает и это соединение, и открытые раньше в
    других потоках — при их следующем запросе."""
    answers = {"ok": False}
    calls: list[sqlite3.Connection] = []

    def hook(conn):
        calls.append(conn)
        return answers["ok"]

    k = Kernel(tmp_path / "h.db", on_connect=(hook,))
    opened, ready, done = threading.Event(), threading.Event(), threading.Event()
    theirs: list[sqlite3.Connection] = []

    def other():
        theirs.append(k.conn())
        k.conn()
        opened.set()
        assert ready.wait(WAIT)
        theirs.append(k.conn())
        k.conn()
        done.set()

    t = threading.Thread(target=other)
    t.start()
    try:
        assert opened.wait(WAIT)
        mine = k.conn()
        k.conn()
        assert calls == [theirs[0], mine], "обращение повторилось до готовой схемы"
        answers["ok"] = True
        k.rehook()
        assert calls == [theirs[0], mine, mine]
        k.conn()
        assert len(calls) == 3, "поставленное ставится снова"
        ready.set()
        assert done.wait(WAIT)
        assert calls == [theirs[0], mine, mine, theirs[0]], "соединение другого потока не доустановлено ровно один раз"
    finally:
        ready.set()
        t.join(WAIT)
        k.close()


def test_close_closes_own_connection_and_the_next_request_opens_a_new_one(kernel):
    old = kernel.conn()
    kernel.close()
    with pytest.raises(sqlite3.ProgrammingError):
        old.execute("SELECT 1")
    assert kernel.conn() is not old
    assert kernel.conn().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0


# ── вложенность и коммит ────────────────────────────────────────────────────

def test_nested_levels_are_one_commit_made_by_the_outer_one(kernel, seen):
    with kernel.tx() as cur:
        _put(cur, "a")
        with kernel.tx() as inner:
            _put(inner, "b")
            with kernel.tx() as deep:
                _put(deep, "c")
        assert _rows(kernel) == {}, "вложенный уровень закоммитил сам"
        assert kernel.commits == 0 and seen == []
    assert _rows(kernel) == {"a": "1", "b": "1", "c": "1"}
    assert kernel.commits == 1 and seen == [DATA]


def test_inside_a_transaction_the_connection_is_hers(kernel):
    with kernel.tx() as cur:
        assert cur.connection is kernel.conn()
        with kernel.tx() as inner:
            assert inner.connection is cur.connection


def test_an_empty_transaction_neither_commits_nor_calls_subscribers(kernel, seen):
    with kernel.tx() as cur:
        cur.execute("SELECT COUNT(*) FROM t").fetchone()
        with kernel.tx():
            pass
    assert kernel.commits == 0 and seen == []


def test_a_failure_rolls_back_every_level(kernel, seen):
    with pytest.raises(ValueError):
        with kernel.tx() as cur:
            _put(cur, "a")
            with kernel.tx() as inner:
                _put(inner, "b")
                raise ValueError("тест")
    assert _rows(kernel) == {} and kernel.commits == 0 and seen == []
    with kernel.tx() as cur:                              # поток свободен: следующая транзакция — обычная
        _put(cur, "after")
    assert _rows(kernel) == {"after": "1"} and kernel.commits == 1


def test_a_nested_failure_caught_inside_does_not_undo_what_was_written(kernel):
    """Точек возврата у вложенных уровней нет: откат — только внешнего уровня."""
    with kernel.tx() as cur:
        _put(cur, "a")
        try:
            with kernel.tx() as inner:
                _put(inner, "b")
                raise ValueError("тест")
        except ValueError:
            pass
    assert _rows(kernel) == {"a": "1", "b": "1"}


def test_a_write_left_pending_outside_is_committed_by_the_next_transaction(kernel, seen):
    _put(kernel.conn(), "raw")
    assert _rows(kernel) == {}
    with kernel.tx():
        pass
    assert _rows(kernel) == {"raw": "1"} and kernel.commits == 1 and seen == [DATA]


# ── замок записи с первой строки ────────────────────────────────────────────

def _locked(path: str) -> bool:
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        other.close()


def test_immediate_takes_the_write_lock_before_the_first_write(kernel):
    with kernel.tx():
        kernel.conn().execute("SELECT COUNT(*) FROM t").fetchone()
        assert not _locked(kernel.path), "отложенная транзакция держит замок с чтения"
    with kernel.tx(immediate=True):
        assert _locked(kernel.path), "замок записи не взят с первой строки"
    assert not _locked(kernel.path)


def test_an_immediate_transaction_that_wrote_nothing_only_lets_the_lock_go(kernel, seen):
    with kernel.tx(immediate=True) as cur:
        cur.execute("SELECT COUNT(*) FROM t").fetchone()
    assert kernel.commits == 0 and seen == [] and not _locked(kernel.path)
    with kernel.tx(immediate=True) as cur:
        _put(cur, "a")
    assert kernel.commits == 1 and seen == [DATA]


def test_immediate_inside_a_running_transaction_changes_nothing(kernel, seen):
    with kernel.tx() as cur:
        with kernel.tx(immediate=True):
            assert not _locked(kernel.path), "вложенный уровень взял замок — вид решает внешний"
        _put(cur, "a")
    assert kernel.commits == 1 and seen == [DATA]


def test_a_refused_lock_leaves_the_thread_outside_any_transaction(kernel, seen):
    """Замок держит писатель другого потока дольше ожидания: отказ — и поток не
    остаётся «внутри» (иначе его записи не коммитились бы никогда, а первая
    держала бы замок до перезапуска)."""
    writer = Kernel(kernel.path)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with writer.tx(immediate=True) as cur:
            _put(cur, "theirs")
            holding.set()
            assert release.wait(WAIT)
        writer.close()

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert holding.wait(WAIT)
        mine = kernel.conn()
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with kernel.tx(immediate=True):
                pytest.fail("тело транзакции исполнилось без замка")
        assert not mine.in_transaction
        with kernel.tx():                                 # не вложенная: читает и ничего не держит
            assert kernel.conn() is mine
        assert kernel.commits == 0 and seen == []
    finally:
        release.set()
        t.join(WAIT)
    with kernel.tx(immediate=True) as cur:
        _put(cur, "mine")
    assert _rows(kernel) == {"theirs": "1", "mine": "1"}, "запись после отказа замка не закоммичена"
    assert kernel.commits == 1 and seen == [DATA]


# ── вид транзакции ──────────────────────────────────────────────────────────

W, C, D = "write", COUNTERS, DATA


@pytest.mark.parametrize("script, kind", [
    ([W], DATA),                                         # непомеченный писатель — данные
    ([W, C], COUNTERS),
    ([W, C, W], DATA),                                   # после отметки счётчиков писали ещё
    ([W, C, W, C], COUNTERS),
    ([W, D], DATA),
    ([W, D, W, C], DATA),                                # старшинство у данных
    ([W, C, W, D], DATA),
    ([W, C, D], DATA),
    ([C, W], DATA),                                      # отметка ДО записи её не покрывает
    ([W, C, C], COUNTERS),
])
def test_the_kind_of_a_transaction(kernel, seen, script, kind):
    with kernel.tx() as cur:
        for n, act in enumerate(script):
            if act == W:
                _put(cur, f"k{n}")
            else:
                kernel.note(act)
    assert seen == [kind]


@pytest.mark.parametrize("inner, outer_after, kind", [
    ([W, C], [], COUNTERS),
    ([W, C], [W], DATA),
    ([W, C], [W, C], COUNTERS),
    ([W, D], [W, C], DATA),
    ([W], [W, C], COUNTERS),                             # отметка покрывает всё записанное до неё
])
def test_the_kind_across_nested_levels(kernel, seen, inner, outer_after, kind):
    def play(cur, script, tag):
        for n, act in enumerate(script):
            if act == W:
                _put(cur, f"{tag}{n}")
            else:
                kernel.note(act)

    with kernel.tx() as cur:
        with kernel.tx() as deep:
            play(deep, inner, "i")
        play(cur, outer_after, "o")
    assert seen == [kind]


def test_the_kind_does_not_leak_into_the_next_transaction(kernel, seen):
    with kernel.tx() as cur:
        _put(cur, "a")
        kernel.note(DATA)
    with kernel.tx() as cur:
        _put(cur, "b")
        kernel.note(COUNTERS)
    with kernel.tx() as cur:
        _put(cur, "c")
    assert seen == [DATA, COUNTERS, DATA]


# ── подписчики коммита ──────────────────────────────────────────────────────

def test_a_failing_subscriber_does_not_fail_the_write_or_the_others(kernel):
    order: list[str] = []

    def boom(kind):
        order.append("boom")
        raise RuntimeError("тест")

    kernel.on_commit(lambda kind: order.append("first"))
    kernel.on_commit(boom)
    kernel.on_commit(lambda kind: order.append("last"))
    with kernel.tx() as cur:
        _put(cur, "a")
    assert order == ["first", "boom", "last"]
    assert _rows(kernel) == {"a": "1"} and kernel.commits == 1
    with kernel.tx() as cur:                              # и поток после этого свободен
        _put(cur, "b")
    assert kernel.commits == 2


def test_subscribers_hear_the_commit_after_it_is_visible(kernel):
    visible: list[dict[str, str]] = []
    kernel.on_commit(lambda kind: visible.append(_rows(kernel)))
    with kernel.tx() as cur:
        _put(cur, "a")
    assert visible == [{"a": "1"}]


# ── close() посреди транзакции ──────────────────────────────────────────────

def test_close_from_another_thread_leaves_the_running_transaction_alone(kernel, seen):
    """Чужое соединение не закрывается (поток может быть внутри запроса на
    нём): хранилище подменяется, транзакция доживает на своём соединении."""
    with kernel.tx() as cur:
        conn = kernel.conn()
        _put(cur, "before")
        _in_thread(kernel.close)
        assert kernel.conn() is conn, "после close() транзакция получила другое соединение — оно ждало бы её же замок"
        _put(cur, "after")
        with kernel.tx() as inner:
            _put(inner, "nested")
    assert _rows(kernel) == {"before": "1", "after": "1", "nested": "1"}
    assert kernel.commits == 1 and seen == [DATA]
    fresh = kernel.conn()
    assert fresh is not conn, "после транзакции поток остался на отпущенном соединении"
    assert fresh.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3


def test_close_in_the_same_thread_closes_the_connection_when_the_transaction_ends(kernel, seen):
    with kernel.tx() as cur:
        conn = kernel.conn()
        _put(cur, "before")
        kernel.close()
        assert kernel.conn() is conn
        _put(cur, "after")
    assert _rows(kernel) == {"before": "1", "after": "1"} and seen == [DATA]
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert kernel.conn() is not conn
    with kernel.tx() as cur:                              # отметка «закрыть на выходе» снята
        _put(cur, "next")
    kernel.conn().execute("SELECT 1")
    assert kernel.commits == 2


def test_close_in_the_same_thread_closes_the_connection_after_a_failed_transaction(kernel):
    conn = kernel.conn()
    with pytest.raises(ValueError):
        with kernel.tx() as cur:
            _put(cur, "lost")
            kernel.close()
            raise ValueError("тест")
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert _rows(kernel) == {}

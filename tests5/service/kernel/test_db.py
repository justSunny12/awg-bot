"""Соединение и транзакции ядра (`kernel/db.py`): вложенность, замок, вид, владелец, сторож записи.

Цена ошибки: вложенная транзакция, закоммиченная отдельно, оставляет половину действия после отказа
второй половины; поток, «застрявший внутри» после отказа замка, больше ничего не коммитит; коммит
счётчиков будит такты, ждущие данных (вечная работа по каждому замеру трафика); такт верхнего не
узнаёт, что нижний записал; запись при следовании за вторым сервером проходит мимо сторожа или
сторож превращает в «удержано» обычное нарушение уникальности.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import threading

import pytest

from awgbot.agent.kernel import errors
from awgbot.agent.kernel.db import COUNTERS, DATA, GUARD_TOKEN, Commit, Kernel


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "a.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT UNIQUE)")
    con.commit()
    con.close()
    return p


@pytest.fixture
def k(path):
    kernel = Kernel(path, busy_timeout_ms=50)
    yield kernel
    kernel.close()


def rows(path) -> list[str]:
    con = sqlite3.connect(path)
    try:
        return [r[0] for r in con.execute("SELECT v FROM t ORDER BY id")]
    finally:
        con.close()


def heard(k: Kernel) -> list[Commit]:
    got: list[Commit] = []
    k.on_commit(got.append)
    return got


def put(k: Kernel, v: str) -> None:
    k.conn().execute("INSERT INTO t (v) VALUES (?)", (v,))


# ── вложенность ──────────────────────────────────────────────────────────────

def test_nested_levels_are_one_commit_made_by_the_outer_one(k, path):
    got = heard(k)
    with k.tx():
        put(k, "a")
        with k.tx():
            put(k, "b")
        assert rows(path) == [], "внутренний уровень закоммитил сам"
    assert rows(path) == ["a", "b"] and len(got) == 1 and k.commits == 1


def test_an_empty_transaction_neither_commits_nor_calls_subscribers(k):
    got = heard(k)
    with k.tx():
        pass
    assert got == [] and k.commits == 0


def test_a_failure_rolls_back_every_level(k, path):
    with pytest.raises(ValueError):
        with k.tx():
            put(k, "a")
            with k.tx():
                put(k, "b")
                raise ValueError("DUMMY")
    assert rows(path) == []


def test_after_a_refused_lock_the_thread_commits_as_before(k, path):
    """`BEGIN IMMEDIATE` при чужом замке — отказ ядра `WriteBusy` с исходной ошибкой базы причиной, но поток
    не остаётся «внутри»: следующая транзакция коммитит, как прежде."""
    k.conn()                                       # соединение открыто до чужого замка: отказ — от BEGIN, а не от WAL
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    with pytest.raises(errors.WriteBusy) as refused:
        with k.tx(immediate=True):
            put(k, "lost")
    holder.execute("ROLLBACK")
    holder.close()
    cause = refused.value.__cause__
    assert isinstance(cause, sqlite3.OperationalError) and cause.sqlite_errorname == "SQLITE_BUSY"
    assert refused.value.why == "write_busy"
    with k.tx():
        put(k, "after")
    assert rows(path) == ["after"], "после отказа замка поток не коммитит"


def test_busy_on_the_first_write_of_a_deferred_transaction_is_the_same_refusal_of_the_lock(k, path):
    """«Занято» на первой записи транзакции без `immediate` — тот же отказ замка, что на `BEGIN IMMEDIATE`: замок
    просила эта запись, транзакцией ничего не записано. Причина — исходная ошибка базы; поток после него коммитит."""
    k.conn()                                       # соединение открыто до чужого замка: отказ — от записи, а не от WAL
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(errors.WriteBusy) as refused:
            with k.tx():
                k.conn().execute("SELECT count(*) FROM t").fetchone()
                put(k, "lost")
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    cause = refused.value.__cause__
    assert isinstance(cause, sqlite3.OperationalError) and cause.sqlite_errorname == "SQLITE_BUSY"
    with k.tx():
        put(k, "after")
    assert rows(path) == ["after"]


def test_busy_after_the_transaction_has_written_stays_a_database_error(k, path):
    """«Занято» после записи этой же транзакции (второе соединение потока упёрлось в свой же замок) — поломка кода,
    а не очередь к базе: остаётся ошибкой базы."""
    with pytest.raises(sqlite3.OperationalError):
        with k.tx():
            put(k, "mine")
            other = sqlite3.connect(path, timeout=0.05)
            try:
                other.execute("INSERT INTO t (v) VALUES ('other')")
            finally:
                other.close()
    assert rows(path) == []


def other_writes(path) -> None:
    """Второе соединение того же потока пишет — упирается в замок, если его держит транзакция соединения ядра."""
    other = sqlite3.connect(path, timeout=0.05)
    try:
        other.execute("INSERT INTO t (v) VALUES ('other')")
    finally:
        other.close()


@pytest.mark.parametrize("form", ["immediate", "nested", "stray"])
def test_busy_under_the_own_lock_stays_a_database_error(k, path, form):
    """Транзакция базы открыта до тела рамки (замок взят `BEGIN IMMEDIATE` или незакоммиченной записью мимо `tx()`):
    «занято» в теле — не просьба первой записи, а второе соединение потока у своего же замка, поломка кода."""
    conn = k.conn()
    try:
        with pytest.raises(sqlite3.OperationalError) as got:
            if form == "stray":
                put(k, "stray")
                with k.tx():
                    other_writes(path)
            else:
                with k.tx(immediate=True):
                    if form == "nested":
                        with k.tx(owner="m"):
                            other_writes(path)
                    else:
                        other_writes(path)
    finally:
        if conn.in_transaction:
            conn.rollback()
    assert not isinstance(got.value, errors.WriteBusy)
    assert rows(path) == []


def test_busy_under_a_snapshot_stays_a_database_error(k, path):
    """Под снимком запись — поломка кода, а «занято» там приходит без ожидания замка: не очередь к базе."""
    conn = k.conn()
    holder = sqlite3.connect(path, isolation_level=None)
    try:
        with pytest.raises(sqlite3.OperationalError) as got:
            with k.snapshot():
                conn.execute("SELECT count(*) FROM t").fetchone()
                holder.execute("BEGIN IMMEDIATE")
                with k.tx():
                    put(k, "under")
    finally:
        if holder.in_transaction:
            holder.execute("ROLLBACK")
        holder.close()
    assert not isinstance(got.value, errors.WriteBusy)
    assert got.value.sqlite_errorname == "SQLITE_BUSY"
    assert rows(path) == []


def busy(name: str, code: int) -> sqlite3.OperationalError:
    e = sqlite3.OperationalError("database is locked")
    e.sqlite_errorname, e.sqlite_errorcode = name, code
    return e


@pytest.mark.parametrize("name, code", [("SQLITE_BUSY_SNAPSHOT", 517), ("SQLITE_BUSY_RECOVERY", 261)])
def test_an_extended_busy_code_is_not_the_refusal_of_the_lock(k, name, code):
    """Различение — по имени кода целиком: расширенный код «занято» из тела рамки выходит тем же объектом, хотя его
    младший байт — тот же `SQLITE_BUSY`."""
    e = busy(name, code)
    with pytest.raises(sqlite3.OperationalError) as got:
        with k.tx():
            raise e
    assert got.value is e


def test_the_plain_busy_code_before_any_write_is_the_refusal_of_the_lock(k):
    e = busy("SQLITE_BUSY", 5)
    with pytest.raises(errors.WriteBusy) as got:
        with k.tx():
            raise e
    assert got.value.__cause__ is e


def test_a_write_under_a_stale_read_stays_a_database_error(k, path):
    """Запись под снимком, устаревшим после чужого коммита (`SQLITE_BUSY_SNAPSHOT`), — поломка кода, а не очередь:
    расширенный код «занято» не принимается за отказ замка."""
    other = sqlite3.connect(path, isolation_level=None)
    conn = k.conn()
    try:
        with pytest.raises(sqlite3.OperationalError) as got:
            with k.snapshot():
                conn.execute("SELECT count(*) FROM t").fetchone()
                other.execute("INSERT INTO t (v) VALUES ('other')")
                with k.tx():
                    put(k, "stale")
    finally:
        if conn.in_transaction:
            conn.rollback()
        other.close()
    assert got.value.sqlite_errorname == "SQLITE_BUSY_SNAPSHOT"
    assert rows(path) == ["other"]


# ── вид и владелец ───────────────────────────────────────────────────────────

def test_an_unmarked_write_before_or_after_a_counters_frame_makes_the_commit_data(k):
    got = heard(k)
    with k.tx():
        put(k, "a")                                # непомеченная запись до рамки счётчиков
        with k.tx(counters=True):
            put(k, "b")
    with k.tx():
        with k.tx(counters=True):
            put(k, "c")
        put(k, "d")                                # и после неё
    assert [c.kind for c in got] == [DATA, DATA], "чужая непомеченная запись объявлена счётчиками"


def test_a_counters_frame_declares_only_what_is_written_under_it(k):
    got = heard(k)
    with k.tx(counters=True):
        put(k, "a")
    with k.tx(counters=True):
        with k.tx():
            put(k, "b")                            # вложенная без слова — как объемлющая
    with k.tx(counters=True):
        with k.tx(counters=False):
            put(k, "c")                            # вложенная «данные» под рамкой счётчиков
    with k.tx():
        with pytest.raises(ValueError):
            with k.tx(counters=True):
                put(k, "d")
                raise ValueError("DUMMY")
        put(k, "e")                                # рамка упала и поймана — дальше снова данные
    with k.tx(counters=True):
        pass                                       # пустая — коммита нет
    with k.tx(immediate=True, counters=True):
        put(k, "f")
        put(k, "g")                                # число записей и замок вид не меняют
    assert [c.kind for c in got] == [COUNTERS, COUNTERS, DATA, DATA, COUNTERS], "вид рамки посчитан не так"


def test_the_commit_names_the_modules_whose_frames_wrote(k):
    got = heard(k)
    with k.tx(owner="slots"):
        put(k, "a")
        with k.tx(owner="devices"):
            put(k, "b")
        with k.tx(owner="traffic"):
            k.conn().execute("SELECT 1").fetchall()
    with k.tx():
        put(k, "c")
    assert got[0].owners == frozenset({"slots", "devices"}), "владельцы транзакции не те"
    assert got[1].owners == frozenset(), "транзакция без имени владельца назвала кого-то"


def test_a_failing_subscriber_does_not_fail_the_write_or_the_others(k, path):
    later: list[Commit] = []

    def bad(c: Commit) -> None:
        raise RuntimeError("DUMMY")

    k.on_commit(bad)
    k.on_commit(later.append)
    with k.tx(owner="slots"):
        put(k, "a")
    assert rows(path) == ["a"] and len(later) == 1


# ── после коммита ────────────────────────────────────────────────────────────

def test_after_commit_runs_after_the_commit_and_never_after_a_rollback(k, path):
    seen: list[list[str]] = []
    with k.tx():
        put(k, "a")
        k.after_commit(lambda: seen.append(rows(path)))
        assert seen == []
    assert seen == [["a"]], "действие после коммита не увидело закоммиченного"
    with pytest.raises(ValueError):
        with k.tx():
            put(k, "b")
            k.after_commit(lambda: seen.append(["rolled"]))
            raise ValueError("DUMMY")
    assert seen == [["a"]], "действие откатившейся транзакции исполнено"
    k.after_commit(lambda: seen.append(["now"]))
    assert seen[-1] == ["now"], "вне транзакции действие не исполнено сразу"


def test_a_failing_after_commit_does_not_cancel_the_commit(k, path):
    def bad() -> None:
        raise RuntimeError("DUMMY")

    with k.tx():
        put(k, "a")
        k.after_commit(bad)
    assert rows(path) == ["a"]


def test_a_write_made_by_an_after_commit_action_is_its_own_committed_transaction(k, path):
    """Действие после коммита пишет своей транзакцией (отметка «письмо ушло»): запись должна закоммититься и
    отпустить замок — иначе она висит незакоммиченной на соединении потока и запирает всех остальных."""
    def mark() -> None:
        with k.tx(immediate=True):
            put(k, "mark")

    with k.tx():
        put(k, "a")
        k.after_commit(mark)
    assert rows(path) == ["a", "mark"], "запись действия после коммита не видна другому соединению"
    assert k.conn().in_transaction is False, "поток остался с открытой транзакцией"
    other = sqlite3.connect(path, timeout=0.05)
    try:
        other.execute("INSERT INTO t (v) VALUES ('other')")      # замок записи свободен
        other.commit()
    finally:
        other.close()
    with k.snapshot():
        assert k.conn().execute("SELECT count(*) FROM t").fetchone()[0] == 3


def test_an_action_after_a_nested_level_waits_for_the_outer_commit(k, path):
    seen: list[list[str]] = []
    with k.tx():
        with k.tx():
            put(k, "a")
            k.after_commit(lambda: seen.append(rows(path)))
        assert seen == [], "действие исполнено до коммита внешнего уровня"
    assert seen == [["a"]]


def test_a_write_statement_that_changed_no_row_is_no_commit_and_wakes_nobody(k):
    """Оператор записи, не нашедший строк, открывает транзакцию, но ничего не меняет: подписчики коммита
    (такты с побудкой, кэши) о нём знать не должны — иначе ежеминутная уборка будит все такты."""
    got = heard(k)
    before = k.commits
    with k.tx(owner="m"):
        k.conn().execute("UPDATE t SET v = 'x' WHERE id = -1")
        k.conn().execute("DELETE FROM t WHERE id = -1")
    assert k.commits == before and got == [], "пустая запись дошла до подписчиков коммита"
    assert k.conn().in_transaction is False, "транзакция пустой записи осталась открытой"


# ── снимок ───────────────────────────────────────────────────────────────────

def test_an_action_named_under_a_snapshot_runs_when_it_ends_and_never_after_a_failure(k, path):
    """Сигнал интерфейсам, названный в пачке чтений под снимком, уходит на выходе из снимка, а не теряется;
    снимок внутри транзакции отдаёт действие её коммиту."""
    ran: list[str] = []
    with k.snapshot():
        with k.snapshot():
            k.after_commit(lambda: ran.append("inner"))
        k.after_commit(lambda: ran.append("outer"))
        assert ran == [], "действие под снимком исполнено до его конца"
    assert ran == ["inner", "outer"], "действие, названное под снимком, потеряно"
    assert k.conn().in_transaction is False
    with pytest.raises(ValueError):
        with k.snapshot():
            k.after_commit(lambda: ran.append("failed"))
            raise ValueError("DUMMY")
    with k.tx():
        with k.snapshot():
            k.after_commit(lambda: ran.append("in_tx"))
        assert ran == ["inner", "outer"], "действие снимка внутри транзакции исполнено до её коммита"
        put(k, "a")
    assert ran == ["inner", "outer", "in_tx"]


def test_a_write_under_a_snapshot_is_an_error_and_never_commits(k, path):
    with pytest.raises(errors.SnapshotWriteError):
        with k.snapshot():
            with k.snapshot():
                put(k, "a")
    assert rows(path) == []


def test_the_reader_sees_the_base_as_it_was_on_entry_while_another_thread_writes(k, path):
    with k.tx():
        put(k, "a")
    def write_elsewhere() -> None:
        with k.tx():
            put(k, "b")
        k.close()

    with k.snapshot():
        first = [r[0] for r in k.conn().execute("SELECT v FROM t")]
        writer = threading.Thread(target=write_elsewhere)
        writer.start()
        writer.join(timeout=10)
        assert not writer.is_alive(), "запись другого потока ждала конца снимка"
        again = [r[0] for r in k.conn().execute("SELECT v FROM t")]
    assert first == again == ["a"], "снимок увидел запись, сделанную после входа"
    assert rows(path) == ["a", "b"]


# ── сторож записи ────────────────────────────────────────────────────────────

def guard(con: sqlite3.Connection) -> bool:
    con.execute(f"CREATE TEMP TRIGGER IF NOT EXISTS t_held BEFORE INSERT ON t BEGIN "
                f"SELECT RAISE(ABORT, '{GUARD_TOKEN}'); END")
    return True


def test_a_write_refused_by_the_guard_is_write_held_and_the_outer_rolls_back(k, path):
    with k.tx():
        put(k, "before")
    k.on_connect(guard)
    with pytest.raises(errors.WriteHeld):
        with k.tx(owner="slots"):
            k.conn().execute("UPDATE t SET v = 'changed'")
            with k.tx():
                put(k, "held")
    assert rows(path) == ["before"], "внешняя транзакция не откатилась"


def test_other_integrity_errors_stay_what_they_are(k):
    with k.tx():
        put(k, "a")
    with pytest.raises(sqlite3.IntegrityError) as e:
        with k.tx():
            put(k, "a")
    assert not isinstance(e.value, errors.WriteHeld)

    def other_raise(con: sqlite3.Connection) -> bool:
        con.execute("CREATE TEMP TRIGGER IF NOT EXISTS t_other BEFORE INSERT ON t BEGIN "
                    "SELECT RAISE(ABORT, 'awg:write_held_not'); END")
        return True

    k.on_connect(other_raise)
    with pytest.raises(sqlite3.IntegrityError) as e2:
        with k.tx():
            put(k, "b")
    assert type(e2.value) is sqlite3.IntegrityError, "текст, лишь начинающийся с токена, сочтён удержанием"


# ── снимок в файл ────────────────────────────────────────────────────────────

def test_a_copy_is_a_consistent_file_readable_only_by_the_owner(k, path, tmp_path):
    with k.tx():
        put(k, "a")
    target = tmp_path / "copy.db"
    k.copy_to(target)
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600, "снимок базы читается не только владельцем"
    assert rows(target) == ["a"]
    with pytest.raises(FileExistsError):
        k.copy_to(target)


def test_after_rollback_runs_only_when_the_outer_transaction_is_rolled_back(tmp_path):
    """Отметку в памяти, поставленную внутри транзакции, снимает её откат: шаг «после отката» идёт после отката
    внешнего уровня, в обратном порядке; коммит его выбрасывает; вне транзакции — ничего."""
    from awgbot.agent.kernel.db import Kernel
    k = Kernel(tmp_path / "rb.db")
    try:
        ran: list[str] = []
        k.after_rollback(lambda: ran.append("outside"))
        assert ran == [], "вне транзакции откатывать нечего"
        with k.tx() as cur:
            cur.execute("CREATE TABLE t (n INTEGER)")
            k.after_rollback(lambda: ran.append("committed"))
        assert ran == [], "коммит исполнил шаг отката"
        with pytest.raises(RuntimeError):
            with k.tx() as cur:
                cur.execute("INSERT INTO t VALUES (1)")
                k.after_rollback(lambda: ran.append("first"))
                with k.tx():
                    k.after_rollback(lambda: ran.append("inner"))
                k.after_rollback(lambda: 1 / 0)                # отказ шага причину отката не заслоняет
                assert ran == [], "шаг отката исполнен до отката внешнего уровня"
                raise RuntimeError("откат")
        assert ran == ["inner", "first"]
        assert k.conn().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
        with k.tx() as cur:
            cur.execute("INSERT INTO t VALUES (2)")
        assert ran == ["inner", "first"], "шаг прошлой транзакции исполнен следующей"
    finally:
        k.close()

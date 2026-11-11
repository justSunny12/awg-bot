"""Ядро агента: номер схемы и шаги.

Шаг схемы односторонний: упавший посреди шаг, оставивший половину правок или
поднятый номер без данных, не чинится ни повтором, ни откатом кода. Поэтому
шаг — одна транзакция вместе с номером, счётчики сверяются до коммита, а база
новее кода и база, созданная не до конца, — отказ старта, а не попытка.
Шаги здесь подставные: таблица шагов продукта проверяется только на форму.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import (KernelError, MigrateError, SchemaAheadError, SchemaPartialError,
                                        StepFailedError, StepTableError, StepUnbalancedError)
from awgbot.agent.kernel.migrate import Step, Tally

pytestmark = pytest.mark.unit


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    yield k
    k.close()


@pytest.fixture
def live(kernel):
    """База прежней схемы: есть `clients` и мешок с тремя ключами."""
    con = kernel.conn()
    con.execute("CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("CREATE TABLE bag (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO bag VALUES (?, ?)", [("a", "1"), ("b", "2"), ("gone", "3")])
    con.commit()
    return kernel


def _dump(kernel) -> tuple[int, list[str]]:
    """Номер и вся база текстом — посторонним соединением (только закоммиченное)."""
    other = sqlite3.connect(kernel.path, timeout=0)
    try:
        return other.execute("PRAGMA user_version").fetchone()[0], list(other.iterdump())
    finally:
        other.close()


def _tables(kernel) -> set[str]:
    return {r[0] for r in kernel.conn().execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


calls: list[int] = []


@pytest.fixture(autouse=True)
def _no_calls():
    calls.clear()


def split_bag(con, ctx):
    """Шаг 1: мешок раскладывается — два ключа в новую таблицу, один снят."""
    calls.append(ctx.number)
    before = con.execute("SELECT COUNT(*) FROM bag").fetchone()[0]
    con.execute("CREATE TABLE st_new (key TEXT PRIMARY KEY, value TEXT)")
    moved = con.execute("INSERT INTO st_new (key, value) SELECT key, value FROM bag WHERE key <> 'gone'").rowcount
    dropped = con.execute("DELETE FROM bag WHERE key = 'gone'").rowcount
    con.execute("DROP TABLE bag")
    return {"bag": Tally(before=before, accounted={"moved": moved, "dropped": dropped})}


def add_column(con, ctx):
    """Шаг 2: правка схемы без данных — счёт пуст."""
    calls.append(ctx.number)
    con.execute("ALTER TABLE clients ADD COLUMN note TEXT")
    return {}


def lose_a_row(con, ctx):
    """Шаг, потерявший строку: было три, учтено две."""
    calls.append(ctx.number)
    con.execute("CREATE TABLE st_lost (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO st_lost (key, value) SELECT key, value FROM st_new WHERE key = 'a'")
    con.execute("DELETE FROM st_new")
    return {"st_new": Tally(before=2, accounted={"moved": 1})}


S1 = Step(1, "5.0.0", "мешок", split_bag)
S2 = Step(2, "5.0.0", "колонка", add_column)


# ── номер ───────────────────────────────────────────────────────────────────

def test_a_base_no_step_has_touched_is_number_zero(kernel):
    assert migrate.user_version(kernel.conn()) == 0


def test_the_number_is_written_and_rolled_back_with_the_transaction(kernel):
    with kernel.tx(immediate=True):
        migrate.set_user_version(kernel.conn(), 7)
    assert _dump(kernel)[0] == 7
    with pytest.raises(ValueError):
        with kernel.tx(immediate=True):
            migrate.set_user_version(kernel.conn(), 8)
            assert migrate.user_version(kernel.conn()) == 8
            raise ValueError("тест")
    assert migrate.user_version(kernel.conn()) == 7 and _dump(kernel)[0] == 7


def test_the_number_takes_only_an_integer(kernel):
    with pytest.raises(ValueError):
        migrate.set_user_version(kernel.conn(), "1; DROP TABLE clients")   # type: ignore[arg-type]


# ── база новее кода ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("steps", [(), (S1,), (S1, S2)])
def test_a_base_newer_than_the_code_is_refused_untouched(live, steps):
    with live.tx(immediate=True):
        migrate.set_user_version(live.conn(), 3)
    before = _dump(live)
    with pytest.raises(SchemaAheadError) as e:
        migrate.run(live, steps=steps)
    assert "база новее кода — `awg-bot rollback` или обновление" in str(e.value)
    assert e.value.why == "schema_ahead" and (e.value.have, e.value.latest) == (3, len(steps))
    assert isinstance(e.value, MigrateError) and isinstance(e.value, KernelError)
    assert _dump(live) == before and calls == []
    with pytest.raises(SchemaAheadError):
        migrate.pending(live.conn(), steps)


def test_an_empty_base_newer_than_the_code_is_refused_too(kernel):
    with kernel.tx(immediate=True):
        migrate.set_user_version(kernel.conn(), 1)
    with pytest.raises(SchemaAheadError):
        migrate.run(kernel, steps=())


# ── пустая и недосозданная база ─────────────────────────────────────────────

def test_an_empty_base_gets_the_last_number_and_no_step_runs(kernel):
    report = migrate.run(kernel, steps=(S1, S2))
    assert (report.before, report.after, report.fresh, report.steps) == (0, 2, True, ())
    assert calls == [] and _dump(kernel)[0] == 2 and _tables(kernel) == set()
    assert migrate.run(kernel, steps=(S1, S2)).fresh           # повтор до создания схемы — то же
    assert migrate.pending(kernel.conn(), (S1, S2)) == 0


def test_with_no_steps_an_empty_base_is_not_written_at_all(kernel):
    seen: list[str] = []
    kernel.on_commit(seen.append)
    report = migrate.run(kernel, steps=())
    assert (report.before, report.after, report.fresh) == (0, 0, True)
    assert not kernel.conn().in_transaction and kernel.commits == 0 and seen == []
    assert _dump(kernel) == (0, ["BEGIN TRANSACTION;", "COMMIT;"])


def test_a_base_with_tables_but_without_the_main_one_is_refused(kernel):
    kernel.conn().execute("CREATE TABLE server_state (key TEXT PRIMARY KEY, value TEXT)")
    before = _dump(kernel)
    with pytest.raises(SchemaPartialError) as e:
        migrate.run(kernel, steps=(S1,))
    assert e.value.why == "schema_partial" and e.value.tables == 1 and "clients" in str(e.value)
    assert _dump(kernel) == before and calls == []
    with pytest.raises(SchemaPartialError):
        migrate.pending(kernel.conn(), (S1,))


def test_on_a_fresh_base_the_start_runs_no_step_and_leaves_the_schema_of_init_schema(tmp_path):
    """Свежая база — не переход: `run` перед `init_schema` и после неё не меняет
    ни байта схемы, шагов не исполняет, а номер у базы сразу последний."""
    from awgbot.infra.db import Database

    def schema(db) -> list[tuple[str, str]]:
        return [(r[0], r[1]) for r in db._connection().execute(
            "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")]

    last = len(migrate.STEPS)
    plain = Database(tmp_path / "plain.db")
    plain.init_schema()
    db = Database(tmp_path / "run.db")
    try:
        assert migrate.run(db._kernel).fresh
        db.init_schema()
        report = migrate.run(db._kernel)
        assert (report.before, report.after, report.fresh, report.steps) == (last, last, False, ())
        assert schema(db) == schema(plain)
        assert migrate.user_version(db._connection()) == migrate.user_version(plain._connection()) == last
    finally:
        db.close()
        plain.close()


# ── шаги ────────────────────────────────────────────────────────────────────

def test_two_steps_run_in_order_each_raising_the_number(live):
    seen: list[str] = []
    live.on_commit(seen.append)
    assert migrate.pending(live.conn(), (S1, S2)) == 2
    report = migrate.run(live, steps=(S1, S2))
    assert calls == [1, 2]
    assert (report.before, report.after, report.fresh) == (0, 2, False)
    assert [(s.number, s.title) for s in report.steps] == [(1, "мешок"), (2, "колонка")]
    assert report.steps[0].counts == {"bag": Tally(before=3, accounted={"moved": 2, "dropped": 1})}
    assert _dump(live)[0] == 2 and "bag" not in _tables(live)
    assert dict(live.conn().execute("SELECT key, value FROM st_new")) == {"a": "1", "b": "2"}
    assert [r[1] for r in live.conn().execute("PRAGMA table_info(clients)")] == ["id", "name", "note"]
    assert live.commits == 1, "шаг с данными — один коммит; шаг одной схемы данных не писал"
    assert migrate.pending(live.conn(), (S1, S2)) == 0


def test_a_second_run_changes_nothing(live):
    migrate.run(live, steps=(S1, S2))
    before, commits = _dump(live), live.commits
    calls.clear()
    report = migrate.run(live, steps=(S1, S2))
    assert calls == [] and report.steps == () and (report.before, report.after) == (2, 2)
    assert _dump(live) == before and live.commits == commits


def test_only_the_steps_above_the_number_run(live):
    migrate.run(live, steps=(S1,))
    calls.clear()
    report = migrate.run(live, steps=(S1, S2))
    assert calls == [2] and (report.before, report.after) == (1, 2)


def test_a_step_whose_counts_do_not_add_up_undoes_itself_and_its_number(live):
    migrate.run(live, steps=(S1,))
    before = _dump(live)
    assert before[0] == 1
    bad = Step(2, "5.0.0", "потеря", lose_a_row)
    with pytest.raises(StepUnbalancedError) as e:
        migrate.run(live, steps=(S1, bad, Step(3, "5.0.0", "дальше", add_column)))
    assert e.value.why == "step_unbalanced" and e.value.number == 2
    assert e.value.lines == ("st_new: до 2, учтено 1 (moved 1)",) and "потеря" in str(e.value)
    assert calls == [1, 2], "после провалившегося шага исполнился следующий"
    assert _dump(live) == before, "провалившийся шаг оставил след в базе"
    assert not live.conn().in_transaction
    assert migrate.run(live, steps=(S1, S2)).after == 2       # база цела: исправленный шаг проходит


@pytest.mark.parametrize("tally", [
    Tally(before=3, accounted={"moved": 4, "dropped": -1}),
    Tally(before=-1, accounted={"moved": -1}),
    Tally(before=1),
])
def test_counts_must_add_up_without_negative_parts(tally):
    assert migrate.unbalanced({"t": tally})
    assert migrate.unbalanced({"t": Tally(before=3, accounted={"moved": 2, "dropped": 1}), "u": Tally(0)}) == ()


def test_a_step_that_raises_is_refused_by_the_name_of_its_cause(live):
    def boom(con, ctx):
        con.execute("CREATE TABLE half (x)")
        con.execute("DELETE FROM bag")
        raise LookupError("ключ без владельца: zzz")

    before = _dump(live)
    with pytest.raises(StepFailedError) as e:
        migrate.run(live, steps=(Step(1, "5.0.0", "мешок", boom),))
    assert e.value.why == "step_failed" and e.value.number == 1
    assert e.value.cause == "LookupError: ключ без владельца: zzz" and isinstance(e.value.__cause__, LookupError)
    assert _dump(live) == before, "упавший шаг оставил половину (правку схемы или данных)"


def test_a_step_may_refuse_with_its_own_reason(live):
    class NoOwner(MigrateError):
        why = "no_owner"

    def refuse(con, ctx):
        con.execute("DELETE FROM bag")
        raise NoOwner("ключ без владельца: zzz")

    before = _dump(live)
    with pytest.raises(NoOwner) as e:
        migrate.run(live, steps=(Step(1, "5.0.0", "мешок", refuse),))
    assert e.value.why == "no_owner" and _dump(live) == before


@pytest.mark.parametrize("how", ["commit", "executescript"])
def test_a_step_that_closes_the_transaction_itself_is_refused(live, how):
    def sneaky(con, ctx):
        con.execute("DELETE FROM bag WHERE key = 'gone'")
        if how == "commit":
            con.commit()
        else:
            con.executescript("CREATE TABLE side (x);")
        return {}

    with pytest.raises(StepFailedError, match="закрыл транзакцию"):
        migrate.run(live, steps=(Step(1, "5.0.0", "мешок", sneaky),))
    assert _dump(live)[0] == 0, "номер поднят у шага, чьи правки шли мимо его транзакции"


def test_a_failed_step_is_logged_with_its_reason(live, caplog):
    import logging
    bad = Step(1, "5.0.0", "потеря", lambda con, ctx: {"bag": Tally(before=3)})
    with caplog.at_level(logging.INFO, logger="awgbot.kernel"):
        with pytest.raises(StepUnbalancedError):
            migrate.run(live, steps=(bad,))
        migrate.run(live, steps=(S1,))
    lines = [r.getMessage() for r in caplog.records]
    assert any("счётчики не сошлись" in ln and "bag: до 3, учтено 0 (ничего)" in ln for ln in lines), lines
    assert any("шаг 1 (мешок) пройден" in ln for ln in lines), lines


# ── таблица шагов ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("numbers", [(2,), (1, 3), (1, 1), (2, 1), (0, 1)])
def test_a_step_table_out_of_order_is_refused_before_anything_runs(live, numbers):
    steps = tuple(Step(n, "5.0.0", f"шаг {n}", add_column) for n in numbers)
    before = _dump(live)
    with pytest.raises(StepTableError) as e:
        migrate.run(live, steps=steps)
    assert e.value.why == "step_table" and calls == [] and _dump(live) == before


def test_the_step_table_of_the_product_is_in_order_and_names_every_step_file():
    """Номера подряд от единицы, у каждого шага — выпуск и название; шаг —
    файл `steps/sNNN.py` или пакет `steps/sNNN/` (шаг из нескольких частей), и
    шаг, которого нет в таблице, никогда не исполнится."""
    migrate.check_table(migrate.STEPS)
    assert all(s.since and s.title for s in migrate.STEPS)
    root = Path(migrate.__file__).parent / "steps"
    files = sorted([p.stem for p in root.glob("*.py") if p.stem != "__init__"]
                   + [p.name for p in root.iterdir() if p.is_dir() and (p / "__init__.py").is_file()])
    assert len(files) == len(set(files)), f"шаг и файлом, и пакетом: {files}"
    assert all(re.fullmatch(r"s\d{3}", f) for f in files), files
    assert files == [f"s{s.number:03d}" for s in migrate.STEPS]
    assert [s.run.__module__.rsplit(".", 1)[-1] for s in migrate.STEPS] == files

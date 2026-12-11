"""Номер схемы и шаги между выпусками 5.x (`kernel/migrate.py`), создание схемы (`kernel/schema.py`).

Какие базы ядро принимает: пустую — схему целиком создаёт `schema.create` с номером `BASE`; базу 5.x —
доводит шагами 5.x; базу прежней линии (номера нет, главная таблица есть) — не открывает
(`SchemaForeignError`), базу, созданную не до конца, — тоже (`SchemaPartialError`); базу новее кода —
отказ. Цена ошибки: агент 5.0.0, открывший базу 4.2.x, переделывает её и теряет данные, которые
перенесла бы программа переноса; шаг, упавший посередине, оставляет базу без номера и без данных;
база, оставленная новым кодом, тихо портится старым.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import errors, migrate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.migrate import BASE, Step, Tally
from tests5.kit import kernel_db



def raw(path: Path, *sql: str, version: int = 0, app: int = 0) -> None:
    """База руками — как её оставил прежний выпуск или оборванный старт."""
    con = sqlite3.connect(path)
    for s in sql:
        con.execute(s)
    con.execute(f"PRAGMA user_version = {version}")
    con.execute(f"PRAGMA application_id = {app}")
    con.commit()
    con.close()


def look(path: Path) -> tuple[int, int, list[str]]:
    con = sqlite3.connect(path)
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        app = con.execute("PRAGMA application_id").fetchone()[0]
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    finally:
        con.close()
    return version, app, names


def base5(path: Path, rows: int = 2) -> None:
    raw(path, "CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT)",
        *[f"INSERT INTO clients (name) VALUES ('p{i}')" for i in range(rows)], version=BASE)


def add_note(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
    before = con.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    con.execute("ALTER TABLE clients ADD COLUMN note TEXT DEFAULT ''")
    return {"clients": Tally(before, {"kept": before})}


def test_the_number_of_the_five_zero_zero_schema_is_base_and_there_are_no_steps():
    assert BASE == 1 and migrate.STEPS == () and migrate.latest() == BASE


def test_a_fresh_base_gets_the_number_of_its_schema(tmp_path):
    """Свежая база создаётся целиком и получает номер `BASE`: следующий старт её не «доводит»."""
    kernel_db(tmp_path / "a.db").close()
    version, _, names = look(tmp_path / "a.db")
    assert version == BASE, "у свежей базы не номер схемы 5.0.0"
    assert {"action_log", "kernel_idem", "ev_outbox"} <= set(names), "таблиц служб ядра нет"
    assert migrate.run(Kernel(tmp_path / "a.db")) == 0


def test_an_empty_base_is_not_a_transition_and_is_not_written(tmp_path):
    path = tmp_path / "a.db"
    raw(path)
    assert migrate.run(Kernel(path)) == 0
    assert look(path) == (0, 0, []), "пустую базу тронул переход"


def test_a_base_of_the_former_line_is_refused_and_left_untouched(tmp_path):
    """База 4.2.x: номера схемы 5.x нет, а главная таблица есть — её открывает только программа переноса."""
    path = tmp_path / "a.db"
    raw(path, "CREATE TABLE clients (id INTEGER PRIMARY KEY)", "CREATE TABLE app_state (key TEXT, value TEXT)")
    before = look(path)
    with pytest.raises(errors.SchemaForeignError) as e:
        migrate.run(Kernel(path))
    assert e.value.why == "schema_foreign"
    assert look(path) == before, "база прежней линии изменена"
    con = sqlite3.connect(path)
    with pytest.raises(errors.SchemaForeignError):
        migrate.require_current(con)
    con.close()


def test_a_base_started_but_not_created_is_refused(tmp_path):
    path = tmp_path / "a.db"
    raw(path, "CREATE TABLE devices (id INTEGER PRIMARY KEY)")
    with pytest.raises(errors.SchemaPartialError) as e:
        migrate.run(Kernel(path))
    assert e.value.tables == 1 and look(path)[0] == 0


def test_a_base_newer_than_the_code_is_refused_untouched(tmp_path):
    path = tmp_path / "a.db"
    base5(path)
    raw(path, version=BASE + 3)
    with pytest.raises(errors.SchemaAheadError) as e:
        migrate.run(Kernel(path))
    assert (e.value.have, e.value.latest) == (BASE + 3, BASE)
    assert look(path)[0] == BASE + 3


def test_steps_of_five_x_run_in_order_once_each(tmp_path):
    path = tmp_path / "a.db"
    base5(path)
    ran: list[int] = []

    def mark(n: int):
        def run(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
            ran.append(ctx.number)
            return add_note(con, ctx) if n == BASE + 1 else {}
        return run

    steps = (Step(BASE + 1, "5.0.1", "заметка", mark(BASE + 1)), Step(BASE + 2, "5.0.2", "ничего", mark(BASE + 2), rev=2))
    assert migrate.run(Kernel(path), steps) == 2
    assert ran == [BASE + 1, BASE + 2]
    assert look(path)[:2] == (BASE + 2, 2), "номер или редакция последнего шага не записаны"
    assert migrate.run(Kernel(path), steps) == 0 and ran == [BASE + 1, BASE + 2], "шаг исполнен второй раз"


def test_only_steps_above_the_number_run(tmp_path):
    path = tmp_path / "a.db"
    base5(path)
    raw(path, version=BASE + 1)
    ran: list[int] = []
    steps = tuple(Step(BASE + i, "5.0.1", "шаг", lambda con, ctx: ran.append(ctx.number) or {}) for i in (1, 2))
    assert migrate.run(Kernel(path), steps) == 1 and ran == [BASE + 2]


@pytest.mark.parametrize("numbers", [(BASE,), (BASE + 2,), (BASE + 1, BASE + 3)])
def test_a_step_table_not_in_order_from_base_is_refused_before_anything_runs(tmp_path, numbers):
    path = tmp_path / "a.db"
    base5(path)
    ran: list[int] = []
    steps = tuple(Step(n, "5.0.1", "шаг", lambda con, ctx: ran.append(1) or {}) for n in numbers)
    with pytest.raises(errors.StepTableError):
        migrate.run(Kernel(path), steps)
    assert ran == [] and look(path)[0] == BASE


def test_a_step_whose_counts_do_not_add_up_undoes_itself_and_its_number(tmp_path):
    path = tmp_path / "a.db"
    base5(path, rows=3)

    def lossy(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
        con.execute("DELETE FROM clients WHERE id = 1")
        return {"clients": Tally(3, {"kept": 2})}

    with pytest.raises(errors.StepUnbalancedError):
        migrate.run(Kernel(path), (Step(BASE + 1, "5.0.1", "потеря", lossy),))
    con = sqlite3.connect(path)
    assert con.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 3, "строки несошедшегося шага потеряны"
    con.close()
    assert look(path)[0] == BASE


def test_a_step_that_raises_or_closes_the_transaction_is_refused_and_the_base_stays(tmp_path):
    path = tmp_path / "a.db"
    base5(path)

    def boom(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
        con.execute("ALTER TABLE clients ADD COLUMN x TEXT")
        raise ValueError("DUMMY")

    def commits(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
        con.execute("ALTER TABLE clients ADD COLUMN y TEXT")
        con.commit()
        return {}

    for fn in (boom, commits):
        with pytest.raises(errors.StepFailedError) as e:
            migrate.run(Kernel(path), (Step(BASE + 1, "5.0.1", "сбой", fn),))
        assert e.value.number == BASE + 1
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(clients)")]
    con.close()
    assert "x" not in cols and look(path)[0] == BASE, "упавший шаг оставил следы"


def test_a_step_without_foreign_keys_checks_them_before_commit(tmp_path):
    path = tmp_path / "a.db"
    raw(path, "CREATE TABLE clients (id INTEGER PRIMARY KEY)",
        "CREATE TABLE devices (id INTEGER PRIMARY KEY, client_id INTEGER REFERENCES clients(id))",
        "INSERT INTO clients (id) VALUES (1)", "INSERT INTO devices (client_id) VALUES (1)", version=BASE)

    def orphan(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
        con.execute("DELETE FROM clients")
        return {}

    with pytest.raises(errors.MigrateError):
        migrate.run(Kernel(path), (Step(BASE + 1, "5.0.1", "сирота", orphan, fk_off=True),))
    assert look(path)[0] == BASE


def test_a_last_number_with_another_revision_is_refused(tmp_path):
    path = tmp_path / "a.db"
    base5(path)
    raw(path, version=BASE + 1, app=1)
    with pytest.raises(errors.SchemaRevError) as e:
        migrate.run(Kernel(path), (Step(BASE + 1, "5.0.1", "шаг", lambda con, ctx: {}, rev=2),))
    assert (e.value.have, e.value.want) == (1, 2)


def test_terminal_tools_refuse_a_base_not_at_the_last_number(tmp_path):
    path = tmp_path / "a.db"
    base5(path)
    steps = (Step(BASE + 1, "5.0.1", "шаг", lambda con, ctx: {}),)
    con = sqlite3.connect(path)
    with pytest.raises(errors.SchemaBehindError):
        migrate.require_current(con, steps)
    migrate.require_current(con)
    con.execute(f"PRAGMA user_version = {BASE + 1}")
    with pytest.raises(errors.SchemaAheadError):
        migrate.require_current(con)
    con.close()


@pytest.mark.parametrize("err", [errors.SchemaAheadError(BASE + 3, BASE), errors.SchemaRevError(BASE, 1, 2)],
                         ids=["ahead", "rev"])
def test_the_advice_of_a_schema_refusal_names_the_way_of_each_role(err):
    """Агент не стартует — совет и серверу (возврат парка), и шлюзу (у него своего возврата нет: снять и поставить
    набором)."""
    assert "awg-bot rollback" in str(err) and "awg-bot uninstall" in str(err), str(err)

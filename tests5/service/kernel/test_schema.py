"""Сбор схемы роли (`kernel/schema.py`): таблицы модулей, службы ядра, таблицы состояния по реестру.

Своего перечня таблиц у ядра нет: описания — у хранилищ владельцев, таблицы состояния — записи
`[state.*]` реестра. Цена ошибки: таблица, описанная двумя модулями, создаётся «как повезёт»;
таблица без записи реестра не попадает ни в копию, ни в реплику, ни в журнал резерва; таблица
состояния, которой нет в базе, роняет первый же такт модуля.
"""
from __future__ import annotations

import sqlite3
import tomllib
import types

import pytest

from awgbot.agent.kernel import migrate, schema
from awgbot.agent.kernel.schema import History, Table
from awgbot.agent.kernel.wiring import AssemblyError, ModuleDef
from awgbot.proto import owners

STATE_TABLES = tuple(tomllib.loads(owners.PATH.read_text(encoding="utf-8"))["state"])
PARTICIPANTS = Table("participants", ("CREATE TABLE participants (id INTEGER PRIMARY KEY, name TEXT)",
                                      "CREATE INDEX participants_name ON participants (name)"))
CLAIMS = Table("claims", ("CREATE TABLE claims (id INTEGER PRIMARY KEY, archived_at TEXT)",))


def mdef(name: str, *tables: Table, histories: tuple[History, ...] = ()) -> ModuleDef:
    store = types.ModuleType(f"{name}_schema")
    store.TABLES = tables                                          # type: ignore[attr-defined]
    store.HISTORIES = histories                                    # type: ignore[attr-defined]
    return ModuleDef(name=name, model=types.ModuleType("m"), api=types.ModuleType("a"), schema=store)


def names(tables) -> list[str]:
    return [t.name for t in tables]


def test_modules_go_first_in_layer_order_then_kernel_services_then_state_tables():
    got = names(schema.collect([mdef("identity", PARTICIPANTS, CLAIMS)]))
    assert got[:2] == ["participants", "claims"], "таблицы модуля не первыми и не в его порядке"
    services = got[2:5]
    assert sorted(services) == ["action_log", "ev_outbox", "kernel_idem"], "службы ядра не следом за модулями"
    assert got[5:] == list(STATE_TABLES), "таблицы состояния не по реестру или не в его порядке"


def test_a_module_without_tables_adds_nothing_and_the_kernel_still_has_its_own():
    bare = ModuleDef(name="settings", model=types.ModuleType("m"), api=types.ModuleType("a"))
    got = names(schema.collect([bare]))
    assert got[:3] and set(got[:3]) == {"action_log", "ev_outbox", "kernel_idem"}


def test_a_table_described_twice_is_an_assembly_error():
    with pytest.raises(AssemblyError, match="participants"):
        schema.collect([mdef("identity", PARTICIPANTS), mdef("users", PARTICIPANTS)])


def test_a_table_the_registry_does_not_know_is_an_assembly_error():
    with pytest.raises(AssemblyError, match="widgets"):
        schema.collect([mdef("health", Table("widgets", ("CREATE TABLE widgets (id INTEGER)",)))])


def test_histories_are_collected_from_the_modules():
    h = History("claims", "archived_at")
    assert schema.histories([mdef("identity", CLAIMS, histories=(h,))]) == (h,)
    assert schema.histories([mdef("identity", CLAIMS)]) == ()


def test_create_builds_everything_with_the_last_number_in_one_go(tmp_path):
    con = sqlite3.connect(tmp_path / "a.db")
    tables = schema.collect([mdef("identity", PARTICIPANTS)])
    schema.create(con, tables)
    con.commit()
    got = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    assert {"participants", "participants_name", "ev_outbox", *STATE_TABLES} <= got
    assert con.execute("PRAGMA user_version").fetchone()[0] == migrate.latest() == migrate.BASE
    con.close()


def test_ensure_adds_only_what_is_missing(tmp_path):
    con = sqlite3.connect(tmp_path / "a.db")
    tables = schema.collect([mdef("identity", PARTICIPANTS)])
    schema.create(con, tables)
    con.execute("DROP TABLE participants")
    con.commit()
    assert schema.ensure(con, tables) == ("participants", "participants_name"), \
        "снятая таблица не досоздана со своим индексом"
    assert schema.ensure(con, tables) == (), "повторная досборка что-то пересоздала"
    con.close()


# ── уборка историй ───────────────────────────────────────────────────────────

@pytest.fixture
def hist(tmp_path):
    from awgbot.agent.kernel.db import Kernel
    from tests5.kit import FakeClock

    con = sqlite3.connect(tmp_path / "h.db")
    con.execute("CREATE TABLE toy_histories (id INTEGER PRIMARY KEY, archived_at TEXT)")
    clock = FakeClock()
    for at in ("2024-12-01T00:00:00+03:00", "2025-01-15T11:59:59+03:00", "2025-01-15T12:00:01+03:00",
               "2026-01-01T00:00:00+03:00"):
        con.execute("INSERT INTO toy_histories (archived_at) VALUES (?)", (at,))
    con.commit()
    con.close()
    kernel = Kernel(tmp_path / "h.db")
    yield kernel, clock
    kernel.close()


def left(kernel) -> list[str]:
    return [r[0] for r in kernel.conn().execute("SELECT archived_at FROM toy_histories ORDER BY id")]


def test_history_rows_older_than_the_term_go_in_batches_and_the_rest_stays(hist):
    kernel, clock = hist
    got = schema.purge_histories(kernel, [History("toy_histories", "archived_at")], 1, clock=clock.clock, batch=1)
    assert got == {"toy_histories": 2}
    assert left(kernel) == ["2025-01-15T12:00:01+03:00", "2026-01-01T00:00:00+03:00"], "срок посчитан не по календарю"


def test_a_term_under_a_year_purges_nothing_and_nothing_to_purge_commits_nothing(hist):
    kernel, clock = hist
    heard: list[object] = []
    kernel.on_commit(heard.append)
    assert schema.purge_histories(kernel, [History("toy_histories", "archived_at")], 0, clock=clock.clock) == {}
    assert len(left(kernel)) == 4, "срок меньше года стёр историю"
    schema.purge_histories(kernel, [History("toy_histories", "archived_at")], 5, clock=clock.clock)
    assert heard == [], "уборка, которой нечего убрать, закоммитила пустое и разбудила такты"


def test_a_history_name_out_of_form_is_refused(hist):
    kernel, clock = hist
    with pytest.raises(ValueError):
        schema.purge_histories(kernel, [History("toy; DROP", "archived_at")], 1, clock=clock.clock)


def test_a_fresh_base_gets_its_line_once_and_every_base_its_own():
    """Линия базы — случайная метка, по которой восстановление копии отличает «тот же сервер» от чужой копии:
    без неё план своей копии всегда «чистый сервер» или «чужая». Пишется при создании базы, один раз."""
    from awgbot.agent.kernel import state

    lines = []
    for _ in range(2):
        con = sqlite3.connect(":memory:")
        schema.create(con, schema.collect([]))
        line = state.get(con, "db_line")
        assert line and len(line) == 16 and int(line, 16) >= 0, "у свежей базы нет линии"
        lines.append(line)
        con.close()
    assert lines[0] != lines[1], "у двух баз одна линия"


def test_a_line_put_over_the_fresh_one_stays():
    """Программа переноса кладёт поверх линию прежней базы — ядро её не меняет."""
    from awgbot.agent.kernel import state

    con = sqlite3.connect(":memory:")
    schema.create(con, schema.collect([]))
    state.put(con, "db_line", "0123456789abcdef")
    con.commit()
    assert state.get(con, "db_line") == "0123456789abcdef"
    con.close()

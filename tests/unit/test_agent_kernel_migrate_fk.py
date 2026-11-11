"""Ядро агента: шаг схемы без внешних ключей и редакция шага.

Перестройка таблицы-родителя (новая таблица, перенос, удаление прежней,
переименование) при включённых внешних ключах каскадом стирает строки детей —
устройства, подписки, пиры; внутри транзакции SQLite ключи не переключает. Шаг
с пометкой `fk_off` идёт с выключенными ключами, перед коммитом база сверяется
`PRAGMA foreign_key_check`, после транзакции ключи возвращаются.

Редакция шага: до выпуска шаг дописывают, и база, переделанная сборкой с прежней
его редакцией, новой уже не получит — она на последнем номере. Такая база —
отказ старта, а не «готова».

Цена ошибки: шаг, стёрший детей каскадом, — потеря устройств всех пользователей;
соединение, оставшееся без ключей после шага, — каскады удаления молча не
работают до перезапуска; база промежуточной сборки, принятая за готовую, —
код читает таблицы, которых в ней нет.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import MigrateError, SchemaRevError, StepFailedError
from awgbot.agent.kernel.migrate import Step, Tally

pytestmark = pytest.mark.unit


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    yield k
    k.close()


@pytest.fixture
def family(kernel):
    """Родитель `clients` и дети с каскадом удаления."""
    con = kernel.conn()
    con.execute("CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT, tg INTEGER)")
    con.execute("CREATE TABLE devices (id INTEGER PRIMARY KEY, "
                "client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE, name TEXT)")
    con.executemany("INSERT INTO clients VALUES (?, ?, ?)", [(1, "а", 11), (2, "б", 22)])
    con.executemany("INSERT INTO devices VALUES (?, ?, ?)", [(1, 1, "тел"), (2, 1, "нб"), (3, 2, "тв")])
    con.commit()
    return kernel


def _fk(kernel) -> int:
    return int(kernel.conn().execute("PRAGMA foreign_keys").fetchone()[0])


def _count(kernel, table: str) -> int:
    return int(kernel.conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def rebuild_parent(con, ctx):
    """Перестройка родителя без столбца `tg`: так, как это делает шаг продукта."""
    before = con.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    con.execute("CREATE TABLE clients_new (id INTEGER PRIMARY KEY, name TEXT)")
    moved = con.execute("INSERT INTO clients_new (id, name) SELECT id, name FROM clients").rowcount
    con.execute("DROP TABLE clients")
    con.execute("ALTER TABLE clients_new RENAME TO clients")
    return {"clients": Tally(before=before, accounted={"moved": moved})}


def rebuild_losing_a_parent(con, ctx):
    """То же, но родитель одной строки детей потерян."""
    con.execute("CREATE TABLE clients_new (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO clients_new (id, name) SELECT id, name FROM clients WHERE id = 1")
    con.execute("DROP TABLE clients")
    con.execute("ALTER TABLE clients_new RENAME TO clients")
    return {"clients": Tally(before=2, accounted={"moved": 1, "dropped": 1})}


# ── без внешних ключей ───────────────────────────────────────────────────────

def test_rebuilding_a_parent_with_keys_on_wipes_the_children(family):
    """Зачем режим нужен: тот же шаг без пометки стирает детей каскадом."""
    migrate.run(family, steps=(Step(1, "5.0.0", "перестройка", rebuild_parent),))
    assert _count(family, "devices") == 0


def test_a_step_without_keys_rebuilds_the_parent_and_keeps_the_children(family):
    report = migrate.run(family, steps=(Step(1, "5.0.0", "перестройка", rebuild_parent, fk_off=True),))
    assert report.after == 1 and _count(family, "devices") == 3 and _count(family, "clients") == 2
    assert [r[1] for r in family.conn().execute("PRAGMA table_info(clients)")] == ["id", "name"]
    assert _fk(family) == 1, "после шага соединение осталось без внешних ключей"
    # ключи снова работают: удаление родителя уносит детей
    with family.tx():
        family.conn().execute("DELETE FROM clients WHERE id = 1")
    assert _count(family, "devices") == 1


def test_a_step_that_orphans_children_fails_and_changes_nothing(family):
    before = list(sqlite3.connect(family.path).iterdump())
    with pytest.raises(StepFailedError) as e:
        migrate.run(family, steps=(Step(1, "5.0.0", "потеря родителя", rebuild_losing_a_parent, fk_off=True),))
    assert "внешние ключи после шага не сходятся — devices (строк 1)" in str(e.value)
    assert list(sqlite3.connect(family.path).iterdump()) == before
    assert migrate.user_version(family.conn()) == 0 and _fk(family) == 1


def test_keys_come_back_after_a_step_that_raised(family):
    def boom(con, ctx):
        con.execute("DROP TABLE devices")
        raise RuntimeError("упал посреди")
    with pytest.raises(StepFailedError):
        migrate.run(family, steps=(Step(1, "5.0.0", "падение", boom, fk_off=True),))
    assert _fk(family) == 1 and _count(family, "devices") == 3


def test_keys_come_back_when_the_write_lock_was_not_taken(family):
    """Замок записи занят другим соединением: шаг не начался, ключи на месте,
    поток пишет и коммитит как прежде."""
    other = sqlite3.connect(family.path, timeout=0)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            migrate.run(family, steps=(Step(1, "5.0.0", "перестройка", rebuild_parent, fk_off=True),))
    finally:
        other.rollback()
        other.close()
    assert _fk(family) == 1
    with family.tx():
        family.conn().execute("INSERT INTO clients VALUES (3, 'в', 33)")
    assert _count(family, "clients") == 3


def test_a_step_without_keys_refuses_to_start_inside_a_transaction(family):
    """Внутри транзакции прагма молча не исполняется — шаг шёл бы с ключами."""
    with family.tx(immediate=True):
        family.conn().execute("INSERT INTO clients VALUES (3, 'в', 33)")
        with pytest.raises(StepFailedError) as e:
            migrate.run(family, steps=(Step(1, "5.0.0", "перестройка", rebuild_parent, fk_off=True),))
        assert "внутри транзакции" in str(e.value)
    assert _count(family, "devices") == 3 and _count(family, "clients") == 3 and _fk(family) == 1


def test_a_connection_that_did_not_get_its_keys_back_is_dropped(family, monkeypatch):
    """Ключи не включились — соединение закрывается: следующее откроется с ними."""
    real = migrate._fk_on

    def stuck(kernel):
        con = kernel.conn()
        con.execute("BEGIN")                             # транзакция осталась открытой — прагма не исполнится
        real(kernel)
    monkeypatch.setattr(migrate, "_fk_on", stuck)
    first = family.conn()
    migrate.run(family, steps=(Step(1, "5.0.0", "перестройка", rebuild_parent, fk_off=True),))
    assert family.conn() is not first and _fk(family) == 1


def test_an_ordinary_step_does_not_touch_the_keys(family):
    seen = []

    def look(con, ctx):
        seen.append(int(con.execute("PRAGMA foreign_keys").fetchone()[0]))
        return {}
    migrate.run(family, steps=(Step(1, "5.0.0", "обычный", look),))
    assert seen == [1] and _fk(family) == 1


# ── редакция шага ────────────────────────────────────────────────────────────

def _noop(con, ctx):
    return {}


def test_a_step_writes_its_revision_next_to_the_number(family):
    migrate.run(family, steps=(Step(1, "5.0.0", "первый", _noop, rev=3),))
    other = sqlite3.connect(family.path)
    assert other.execute("PRAGMA user_version").fetchone()[0] == 1
    assert other.execute("PRAGMA application_id").fetchone()[0] == 3


def test_a_failed_step_leaves_the_former_revision(family):
    def boom(con, ctx):
        raise RuntimeError("нет")
    with pytest.raises(StepFailedError):
        migrate.run(family, steps=(Step(1, "5.0.0", "первый", boom, rev=3),))
    assert migrate.revision(family.conn()) == 0 and migrate.user_version(family.conn()) == 0


@pytest.mark.parametrize("base, code", [(0, 1), (1, 2), (2, 1)])
def test_a_base_remade_by_another_revision_of_the_last_step_is_refused(family, base, code):
    """Номер последний, редакция другая (и старше, и новее кода) — отказ и у
    старта службы, и у инструмента терминала; база не тронута."""
    migrate.run(family, steps=(Step(1, "5.0.0", "первый", _noop, rev=base),))
    steps = (Step(1, "5.0.0", "первый", _noop, rev=code),)
    before = list(sqlite3.connect(family.path).iterdump())
    for call in (lambda: migrate.run(family, steps=steps), lambda: migrate.pending(family.conn(), steps),
                 lambda: migrate.require_current(family.conn(), steps)):
        with pytest.raises(SchemaRevError) as e:
            call()
        assert isinstance(e.value, MigrateError) and e.value.why == "schema_rev"
        assert (e.value.number, e.value.have, e.value.want) == (1, base, code)
        assert f"редакция базы {base}, код ждёт {code}" in str(e.value) and "awg-bot rollback" in str(e.value)
    assert list(sqlite3.connect(family.path).iterdump()) == before


def test_the_revision_of_passed_steps_is_not_asked_of_a_base_below_the_last_number(family):
    """База на шаге 1 прежней редакции первого шага доходит до шага 2: её первый
    шаг — выпущенный, сверять его редакцию не с чем."""
    migrate.run(family, steps=(Step(1, "5.0.0", "первый", _noop, rev=0),))
    steps = (Step(1, "5.0.0", "первый", _noop, rev=5), Step(2, "5.1.0", "второй", _noop, rev=1))
    assert migrate.pending(family.conn(), steps) == 1
    report = migrate.run(family, steps=steps)
    assert report.after == 2 and migrate.revision(family.conn()) == 1


def test_a_fresh_base_is_stamped_with_the_number_and_the_revision(kernel):
    steps = (Step(1, "5.0.0", "первый", _noop, rev=4),)
    report = migrate.run(kernel, steps=steps)
    assert report.fresh and migrate.user_version(kernel.conn()) == 1 and migrate.revision(kernel.conn()) == 4
    migrate.run(kernel, steps=steps)                     # повтор — ничего
    con = kernel.conn()
    con.execute("CREATE TABLE clients (id INTEGER PRIMARY KEY)")
    con.commit()
    migrate.require_current(con, steps)                  # живая база с отметками свежей — на схеме кода


def test_the_schema_created_at_once_carries_the_revision_of_the_last_step(tmp_path, monkeypatch):
    """`init_schema` на пустой базе ставит те же отметки, что оставил бы шаг."""
    from awgbot.infra.db import Database
    steps = (Step(1, "5.0.0", migrate.STEPS[0].title, migrate.STEPS[0].run, fk_off=migrate.STEPS[0].fk_off, rev=7),)
    monkeypatch.setattr(migrate, "STEPS", steps)
    monkeypatch.setattr(migrate.stamp, "__defaults__", (steps,))
    monkeypatch.setattr(migrate.pending, "__defaults__", (steps,))
    monkeypatch.setattr(migrate.require_current, "__defaults__", (steps,))
    db = Database(str(tmp_path / "bot.db"))
    try:
        db.init_schema()
        con = sqlite3.connect(str(tmp_path / "bot.db"))
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
        assert con.execute("PRAGMA application_id").fetchone()[0] == 7
        db.init_schema()                                 # повтор на своей схеме — без отказа
    finally:
        db.close()

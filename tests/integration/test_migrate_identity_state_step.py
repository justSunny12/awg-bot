"""Шаг 3 схемы: таблица состояния модуля идентичности у базы, прошедшей шаги 1 и 2 без неё.

Счёт неверных кодов администратора — ключ состояния модуля идентичности; его таблица
создаётся по записи реестра владения. База, которую шаги 1 и 2 перевели до этой записи,
таблицы не имеет.

Цена ошибки: таблицы нет — первое же предъявление кода администратора на обновлённом
хосте падает, и администратора не назначить и не заменить; шаг, задевший строки, —
состояние других модулей после обновления не то; прежние шаги, задетые новым, — база
установки 4.2 не переводится.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.identity.model import ADMIN_MISS_MAX, CODE_BODY
from awgbot.agent.identity.ops import Identity
from awgbot.agent.identity.store import MISSES
from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.steps import s001, s002, s003
from awgbot.infra.db import Database
from awgbot.proto.errors import ApiError
from tests.integration.test_migrate_420 import _migrated, _restore

pytestmark = pytest.mark.integration

TABLE = "st_identity"


def _tables(path: Path) -> set[str]:
    con = sqlite3.connect(str(path))
    try:
        return {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        con.close()


def _content(path: Path) -> dict[str, list[tuple]]:
    con = sqlite3.connect(str(path))
    try:
        names = sorted(str(r[0]) for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"))
        return {t: con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in names if t != TABLE}
    finally:
        con.close()


def _at_step_two(path: Path) -> None:
    """База 4.2 из набора `clean`, переведённая шагами 1 и 2, — без таблицы, как у хоста,
    прошедшего их до записи модуля в реестре."""
    _restore("clean", path)
    kernel = Kernel(str(path))
    try:
        migrate.run(kernel, steps=migrate.STEPS[:2], schema=tuple(Database.schema_statements()))
        with kernel.tx(immediate=True):
            kernel.conn().execute(f"DROP TABLE {TABLE}")
    finally:
        kernel.close()


def test_the_steps_before_it_stay_as_they_were_and_it_is_the_last():
    assert [(s.number, s.title, s.run, s.fk_off, s.rev) for s in migrate.STEPS[:2]] == [
        (1, s001.TITLE, s001.run, True, 2), (2, s002.TITLE, s002.run, False, 1)], "прежние шаги задеты"
    last = migrate.STEPS[-1]
    assert last.run is s003.run and last.number == len(migrate.STEPS) == 3 and not last.fk_off


def test_a_base_of_two_steps_gets_the_table_and_nothing_else_changes(tmp_path):
    path = tmp_path / "bot.db"
    _at_step_two(path)
    assert TABLE not in _tables(path)
    before = _content(path)
    kernel = Kernel(str(path))
    try:
        assert migrate.pending(kernel.conn()) == 1
        report = migrate.run(kernel, schema=tuple(Database.schema_statements()))
        assert (report.before, report.after, report.fresh) == (2, 3, False)
        assert [(d.number, dict(d.counts)) for d in report.steps] == [(3, {})]
        assert migrate.user_version(kernel.conn()) == 3
        assert migrate.revision(kernel.conn()) == migrate.STEPS[-1].rev
        assert kernel.conn().execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0] == 0, "счёт начинается пустым"
    finally:
        kernel.close()
    assert TABLE in _tables(path) and _content(path) == before


def test_after_the_step_wrong_admin_codes_are_counted_on_that_base(tmp_path):
    path = tmp_path / "bot.db"
    _at_step_two(path)
    kernel = Kernel(str(path))
    try:
        migrate.run(kernel, schema=tuple(Database.schema_statements()))
        ident = Identity(kernel, clock=Clock(), actor=lambda: "telegram:5550001", completes={})
        seen = []
        for _ in range(ADMIN_MISS_MAX + 1):
            with pytest.raises(ApiError) as e:
                ident.claim("A" + "y" * CODE_BODY)
            seen.append((e.value.name, e.value.data.get("why")))
        assert seen == [("failed", "code_unknown")] * ADMIN_MISS_MAX + [("denied", "too_many")]
    finally:
        kernel.close()


def test_a_4_2_base_comes_through_all_the_steps_with_the_table(tmp_path):
    path = _restore("users", tmp_path / "bot.db")
    db, report = _migrated(path)
    try:
        assert report.after == len(migrate.STEPS) and [d.number for d in report.steps] == [1, 2, 3]
    finally:
        db.close()
    assert TABLE in _tables(path)


def test_a_base_that_has_the_table_is_left_as_it_is(tmp_path):
    path = tmp_path / "bot.db"
    _restore("clean", path)
    kernel = Kernel(str(path))
    try:
        migrate.run(kernel, steps=migrate.STEPS[:2], schema=tuple(Database.schema_statements()))
        with kernel.tx(immediate=True):
            kernel.conn().execute(f"INSERT INTO {TABLE} (key, value, updated_at) VALUES (?, 'DUMMY', '')", (MISSES,))
        migrate.run(kernel, schema=tuple(Database.schema_statements()))
        assert [tuple(r) for r in kernel.conn().execute(f"SELECT key, value FROM {TABLE}")] == [(MISSES, "DUMMY")]
        assert migrate.user_version(kernel.conn()) == 3
    finally:
        kernel.close()


def test_a_failed_commit_leaves_the_base_at_two_without_the_table(tmp_path):
    """Таблица и номер схемы — одна транзакция: провал шага не оставляет базу между номерами."""
    path = tmp_path / "bot.db"
    _at_step_two(path)

    def broken(con, ctx):
        s003.run(con, ctx)
        raise RuntimeError("DUMMY")
    steps = (*migrate.STEPS[:2], migrate.Step(3, "5.0.0", s003.TITLE, broken, rev=1))
    kernel = Kernel(str(path))
    try:
        with pytest.raises(migrate.MigrateError):
            migrate.run(kernel, steps=steps, schema=tuple(Database.schema_statements()))
        assert migrate.user_version(kernel.conn()) == 2
    finally:
        kernel.close()
    assert TABLE not in _tables(path)


def test_a_fresh_base_is_born_with_the_table_and_the_last_number(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    try:
        db.init_schema()
        assert migrate.user_version(db._connection()) == len(migrate.STEPS)
    finally:
        db.close()
    assert TABLE in _tables(tmp_path / "bot.db")

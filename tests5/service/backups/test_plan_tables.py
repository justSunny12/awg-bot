"""План восстановления над базой, где нет таблиц модуля (роль без модуля): пусто по перечню таблиц самой
базы; прочие отказы базы — наружу.

Цена ошибки: план над базой шлюза или старой роли падает и восстановление не предлагается вовсе, а сломанная
схема копии молча читается как «профилей нет» — и копия чужого сервера ложится поверх своих данных.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.backups import plan
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.kernel.wholedb import Ro, open_ro


@pytest.fixture
def base(tmp_path):
    """Файл базы с этими запросами — читателем только на чтение, без проверки таблиц состояния."""
    opened: list[Ro] = []

    def _base(*sql: str) -> Ro:
        path = tmp_path / f"base{len(opened)}.db"
        con = sqlite3.connect(path)
        for one in sql:
            con.execute(one)
        con.commit()
        con.close()
        opened.append(open_ro(path, probe=False))
        return opened[-1]
    yield _base
    for db in opened:
        db.close()


def test_a_base_without_the_tables_has_no_profiles(base):
    assert plan.profiles_besides_admin(base()) == 0


def test_one_missing_table_of_the_query_is_enough_for_empty(base):
    db = base("CREATE TABLE clients (id INTEGER, is_service INTEGER, participant_id INTEGER)",
              "INSERT INTO clients VALUES (1, 0, NULL)")
    assert plan.profiles_besides_admin(db) == 0


def test_with_the_tables_the_profiles_are_counted(base):
    db = base("CREATE TABLE clients (id INTEGER, is_service INTEGER, participant_id INTEGER)",
              "CREATE TABLE participant_roles (participant_id INTEGER, role TEXT)",
              "INSERT INTO clients VALUES (1, 0, NULL)", "INSERT INTO clients VALUES (2, 1, NULL)")
    assert plan.profiles_besides_admin(db) == 1


def test_a_broken_schema_is_not_read_as_empty(base):
    db = base("CREATE TABLE clients (id INTEGER)", "CREATE TABLE participant_roles (participant_id INTEGER)")
    with pytest.raises(DbFileError):
        plan.profiles_besides_admin(db)

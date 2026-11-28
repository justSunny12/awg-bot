"""План восстановления над базой, где нет таблиц модуля (роль без модуля): пусто по перечню таблиц самой
базы; прочие отказы базы — наружу.

Цена ошибки: план над базой шлюза или старой роли падает и восстановление не предлагается вовсе, а сломанная
схема копии молча читается как «профилей нет» — и копия чужого сервера ложится поверх своих данных.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.backups import plan


def _base(*sql: str) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for one in sql:
        con.execute(one)
    return con


def test_a_base_without_the_tables_has_no_profiles():
    assert plan.profiles_besides_admin(_base()) == 0


def test_one_missing_table_of_the_query_is_enough_for_empty():
    con = _base("CREATE TABLE clients (id INTEGER, is_service INTEGER, participant_id INTEGER)",
                "INSERT INTO clients VALUES (1, 0, NULL)")
    assert plan.profiles_besides_admin(con) == 0


def test_with_the_tables_the_profiles_are_counted():
    con = _base("CREATE TABLE clients (id INTEGER, is_service INTEGER, participant_id INTEGER)",
                "CREATE TABLE participant_roles (participant_id INTEGER, role TEXT)",
                "INSERT INTO clients VALUES (1, 0, NULL)", "INSERT INTO clients VALUES (2, 1, NULL)")
    assert plan.profiles_besides_admin(con) == 1


def test_a_broken_schema_is_not_read_as_empty():
    con = _base("CREATE TABLE clients (id INTEGER)", "CREATE TABLE participant_roles (participant_id INTEGER)")
    with pytest.raises(sqlite3.OperationalError):
        plan.profiles_besides_admin(con)

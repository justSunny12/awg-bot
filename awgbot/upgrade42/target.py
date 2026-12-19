"""target.py — что 5.0.0 ждёт от новой установки: схема базы роли.

Единственный файл программы, который знает части 5.0.0: берёт их объявления (таблицы модулей роли), а не исполнение.
Своей копии схемы у программы нет — она разошлась бы с продуктом молча.
"""
from __future__ import annotations

import sqlite3

from awgbot.agent import roles
from awgbot.agent.kernel import schema

from .catalog import Role


def create(con: sqlite3.Connection, role: Role) -> None:
    """Пустая база роли в открытой транзакции вызывающего: таблицы, номер схемы, линия базы."""
    if not con.in_transaction:
        raise RuntimeError("схему создают в транзакции, которая кладёт и строки")
    schema.create(con, schema.collect(roles.defs(role)))

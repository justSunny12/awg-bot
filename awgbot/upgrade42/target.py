"""target.py — что 5.0.0 ждёт от новой установки: схема базы роли, её настройки и где они лежат.

Единственный файл программы, который знает части 5.0.0: берёт их объявления (таблицы модулей роли), а не исполнение.
Своей копии схемы у программы нет — она разошлась бы с продуктом молча.
"""
from __future__ import annotations

import sqlite3

from awgbot.agent import roles
from awgbot.agent.kernel import schema
from awgbot.agent.settings import model as settings
from awgbot.common import conflayout

from .catalog import Role


def create(con: sqlite3.Connection, role: Role) -> None:
    """Пустая база роли в открытой транзакции вызывающего: таблицы, номер схемы, линия базы."""
    if not con.in_transaction:
        raise RuntimeError("схему создают в транзакции, которая кладёт и строки")
    schema.create(con, schema.collect(roles.defs(role)))


def declared(role: Role) -> frozenset[str]:
    """Настройки, которые читает роль: «основа.путь», как и в 4.2.0."""
    return frozenset(s.key for s in settings.collect(tuple(d.model for d in roles.defs(role))))


def place(key: str) -> tuple[str, str]:
    """Где 5.0.0 держит настройку: файл от `/etc/awg-bot` и путь в нём."""
    return conflayout.locate(key)

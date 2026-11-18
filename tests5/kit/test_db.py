"""Самопроверка объявления модуля по форме пакета (`kit.db.module_def`): где лежит описание таблиц.

Цена ошибки: стенд модуля с хранилищем одним файлом собирает базу без его таблиц — тесты модуля
падают на «нет таблицы» или, хуже, проходят над чужой схемой.
"""
from __future__ import annotations

import sys
import types

from awgbot.agent.kernel.schema import Table
from tests5.kit import module_def

TOY = Table("toys", ("CREATE TABLE toys (id INTEGER PRIMARY KEY)",))


def _package(monkeypatch, name: str, **parts: types.ModuleType) -> None:
    pkg = types.ModuleType(f"awgbot.agent.{name}")
    pkg.__path__ = []                                              # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, pkg.__name__, pkg)
    for part in ("model", "api"):
        monkeypatch.setitem(sys.modules, f"{pkg.__name__}.{part}", types.ModuleType(f"{pkg.__name__}.{part}"))
    for part, mod in parts.items():
        monkeypatch.setitem(sys.modules, f"{pkg.__name__}.{part}", mod)


def test_a_single_store_file_with_tables_is_the_schema_of_the_module(monkeypatch):
    store = types.ModuleType("awgbot.agent.toyflat.store")
    store.TABLES = (TOY,)                                          # type: ignore[attr-defined]
    _package(monkeypatch, "toyflat", store=store)
    assert module_def("toyflat").schema is store


def test_a_single_store_file_without_tables_is_no_schema(monkeypatch):
    _package(monkeypatch, "toybare", store=types.ModuleType("awgbot.agent.toybare.store"))
    assert module_def("toybare").schema is None

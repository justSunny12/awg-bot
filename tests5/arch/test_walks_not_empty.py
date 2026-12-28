"""Обход, который сторож помнит на процесс прогона, на пустом перечне файлов — провал, а не «нарушений нет».

Цена ошибки: корень переехал или образец пути перестал что-либо находить — сторож молча зелёный, и память обхода
разносит этот ответ по всем проверкам файла.
"""
from __future__ import annotations

import importlib

import pytest

# модуль сторожа → чем он берёт файлы, как выглядит «пусто», чей обход и его аргументы
WALKS = [
    ("tests5.arch.test_sqlite", "_files", lambda: [], "_scan", ()),
    ("tests5.arch.test_inherit", "_files", lambda: [], "_scan", ()),
    ("tests5.arch.test_imports_host", "_in_parts", lambda: [], "_found", ()),
    ("tests5.arch.test_sql_fence", "_files", lambda roots: [], "_read", ("awgbot",)),
    ("tests5.guards.test_text_workdoc_refs", "_files", lambda: iter(()), "_hits", ()),
    ("tests5.guards.test_outbound_timeouts", "PY_FILES", [], "_all_py_hits", ()),
]


@pytest.mark.parametrize("guard, source, empty, walk, args", WALKS, ids=[w[0].rsplit("_", 1)[-1] for w in WALKS])
def test_a_remembered_walk_over_nothing_is_a_failure(monkeypatch, guard, source, empty, walk, args):
    module = importlib.import_module(guard)
    monkeypatch.setattr(module, source, empty)
    with pytest.raises(AssertionError):
        getattr(module, walk).__wrapped__(*args)            # мимо памяти: ответ настоящего обхода не трогаем

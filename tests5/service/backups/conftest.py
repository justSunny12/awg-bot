"""Стенд backups: модуль своей сборкой над подставными соседями и службой хоста, каталог данных — временный.

`b.api` — исполнитель модуля; `b.w` — соседи и порты (`b.w.held`, `b.w.invite_live`, `b.w.box`, …);
`b.w.host` — подставная служба хоста; `b.dir` — каталог копий; `b.files()` — все файлы каталога данных;
`b.st.clock` — часы; `b.events` — выпущенные события.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Bk


@pytest.fixture
def b(tmp_path, monkeypatch) -> Bk:
    return Bk(tmp_path, monkeypatch)


@pytest.fixture
def make(tmp_path, monkeypatch):
    """Стенд со своими настройками (`settings=`), выпуском (`release=`) или ролью (`role=`); `sub` — свой
    подкаталог (два сервера в одном тесте: каталог данных у каждого свой)."""
    def _make(sub: str = "", **kw: Any) -> Bk:
        return Bk(tmp_path / sub if sub else tmp_path, monkeypatch, **kw)
    return _make

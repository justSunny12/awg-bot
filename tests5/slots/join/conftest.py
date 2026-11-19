"""Стенд сопряжения шлюза: общий стенд слотов (`tests5/slots/_make.py`) и дополнения порции (`_make.py` рядом) —
шлюзовая сторона новых линков, токен команды, сессия подставного шлюза, перезапуск агента."""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Stand


@pytest.fixture
def w(tmp_path) -> Stand:
    return Stand(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), поставщиками чужой формы (`foreign=True`), I1 сервера
    (`server_i1=`)."""
    def _make(**kw: Any) -> Stand:
        return Stand(tmp_path, **kw)
    return _make

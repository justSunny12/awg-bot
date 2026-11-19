"""Стенд смены ключей линка и бота шлюза: общий стенд слотов и дополнения порций S6/S7
(`tests5/slots/join/_make.py`) — шлюзовая сторона линка с I1, I1 сервера, сессия подставного шлюза, перезапуск."""
from __future__ import annotations

from typing import Any

import pytest

from ..join._make import Stand


@pytest.fixture
def w(tmp_path) -> Stand:
    return Stand(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), I1 сервера (`server_i1=`), поставщиками чужой формы."""
    def _make(**kw: Any) -> Stand:
        return Stand(tmp_path, **kw)
    return _make

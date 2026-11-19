"""Стенд порции slots.lanmap: настоящие access, identity, users, devices под слотами; служба хоста (`route.lanmap_*`),
нижние вне области людей, порты верхних и шлюзы — подставные (`tests5/slots/_make.py`); ответы нижних, которых
общий стенд не даёт, — `prime` до сборки (`LanSlots`, `./_make.py`).
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import LanSlots


@pytest.fixture
def w(tmp_path) -> LanSlots:
    return LanSlots(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`) — пространство и подсети линков читаются при сборке."""
    def _make(**kw: Any) -> LanSlots:
        return LanSlots(tmp_path, **kw)
    return _make

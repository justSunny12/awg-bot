"""Стенд порции slots.link: настоящие access, identity, users, devices под ним; служба хоста, нижние вне области людей,
порты верхних и шлюзы — подставные (`tests5/slots/_make.py`).

`w.usable_slot(1)` — слот, заведённый сопряжением; `w.transfer_slot(2)` — слот, перенесённый с 4.2.x («голая
карточка»); `w.trail` — порты верхних и служба хоста по порядку; `w.up` — их ответы.
"""
from __future__ import annotations

from typing import Any

import pytest

from .._make import Slots


@pytest.fixture
def w(tmp_path) -> Slots:
    return Slots(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), поставщиками чужой формы (`foreign=True`) или исполнениями
    `devices.Lifecycle` модулей выше (`lifecycle=`)."""
    def _make(**kw: Any) -> Slots:
        return Slots(tmp_path, **kw)
    return _make

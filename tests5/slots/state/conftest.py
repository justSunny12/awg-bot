"""Стенд порции снимка шлюза, копии его настроек, своих списков, служб, фидов и доверенных адресов: тот же стенд,
что у документа (`tests5/slots/cfg/_make.py`, файл фидов — во временном каталоге); сессия канала — `Sess(w, n)`.

`w.usable_slot(1)` — слот, заведённый сопряжением; `w.transfer_slot(2)` — слот чужой линии («голая карточка»);
`w.trail` — порты верхних и служба хоста по порядку; `w.up` — их ответы; `w.low` — ответы нижних.
"""
from __future__ import annotations

from typing import Any

import pytest

from ..cfg._make import Stand


@pytest.fixture
def w(tmp_path) -> Stand:
    return Stand(tmp_path)


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`) или поставщиками чужой формы (`foreign=True`)."""
    def _make(**kw: Any) -> Stand:
        return Stand(tmp_path, **kw)
    return _make

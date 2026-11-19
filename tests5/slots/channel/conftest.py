"""Стенд канала конфигурации: общий стенд слотов (`tests5/slots/_make.py`) с линками на петле и слушателем канала,
который запускает тест (`_make.Chan`, догадка транспорта — там же).

`w.usable_slot(1)` — слот, заведённый сопряжением; `w.transfer_slot(1)` — слот, перенесённый с 4.2.x; `w.listen()` —
слушатель канала; `w.session(1)` — открытая сессия подставного шлюза слота; `w.connect(1)` — голое соединение.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Chan


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), поставщиками чужой формы (`foreign=True`), подсетями линков
    (`cidrs=`); на выходе теста слушатели останавливаются, соединения закрываются."""
    made: list[Chan] = []

    def _make(**kw: Any) -> Chan:
        w = Chan(tmp_path / f"stand{len(made)}", **kw)
        made.append(w)
        return w
    yield _make
    for w in made:
        w.close()


@pytest.fixture
def w(make) -> Chan:
    return make()

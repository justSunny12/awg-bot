"""Стенд traffic: настоящие access, identity, users, devices, blocks под ним; счётчики ядра — подставной
`peers.show` (`w.wg`), загрузка хоста — подставной `health.boot` (`w.health.reboot()`).

`w.use(d, n)` — расход записи растёт на `n` байт между двумя опросами; `w.month(d)` — месяц записи чтением
договора; `w.reasons(d)` — причины устройства чтением `blocks`.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Area


@pytest.fixture
def w(tmp_path) -> Area:
    return Area(tmp_path, upto="traffic")


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), поясом показа (`tz=`) или моментом начала (`start=`)."""
    def _make(**kw: Any) -> Area:
        return Area(tmp_path, upto="traffic", **kw)
    return _make

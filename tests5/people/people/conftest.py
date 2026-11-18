"""Стенд people: настоящие access, identity, users, devices, blocks, traffic, subscription под ним; достройщик
приглашения — `people/serves.py::Invites`.

`w.use(d, n)` — расход записи растёт на `n` байт между двумя опросами; `w.month(d)` — месяц записи чтением
договора; `w.reasons(d)` — причины устройства чтением `blocks`.
"""
from __future__ import annotations

from typing import Any

import pytest

from ..traffic._make import Area


@pytest.fixture
def w(tmp_path) -> Area:
    """Стенд с назначенным администратором (аккаунт `telegram:1`, `w.as_(1)`)."""
    made = Area(tmp_path, upto="people")
    made.admin()
    return made


@pytest.fixture
def make(tmp_path):
    """Стенд со своими настройками (`settings=`), поясом показа (`tz=`) или моментом начала (`start=`);
    `sub=` — свой каталог базы (два стенда в одном тесте). Администратор назначен."""
    def _make(sub: str = "", **kw: Any) -> Area:
        path = tmp_path / sub if sub else tmp_path
        path.mkdir(exist_ok=True)
        made = Area(path, upto="people", **kw)
        made.admin()
        return made
    return _make


@pytest.fixture
def bare(tmp_path) -> Area:
    """Стенд установки, где администратор ещё не назначен (первое устройство из терминала)."""
    return Area(tmp_path, upto="people")

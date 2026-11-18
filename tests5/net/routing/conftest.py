"""Стенд routing: настоящие люди снизу (`access`, `identity`, `users`, `devices`), routing над той же базой.

`w.admin(1)` — администратор (аккаунт `telegram:1`); `w.user(700)` — профиль владельца; `w.dev(p)` — устройство
профиля; `w.hand(d, 700, 800)` — устройство, переданное кодом; `w.allow(p)` — выдача администратором.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import World


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)


@pytest.fixture
def make(tmp_path):
    def _make(**kw: Any) -> World:
        return World(tmp_path, **kw)
    return _make

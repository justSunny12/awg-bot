"""Стенд канала шлюза: `ch` — модуль над подставной обвязкой и подставным сервером (`_make.Ch`), части канала
тест добавляет в `ch.scene` до первого обращения к `ch.api` (сборка — при первом обращении); на выходе теста
долгая задача останавливается, соединения закрываются."""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Ch


@pytest.fixture
def make(tmp_path):
    made: list[Ch] = []

    def _make(**kw: Any) -> Ch:
        c = Ch(tmp_path / f"stand{len(made)}", **kw)
        made.append(c)
        return c
    yield _make
    for c in made:
        c.close()


@pytest.fixture
def ch(make) -> Ch:
    return make()

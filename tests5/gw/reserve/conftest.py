"""Стенд модуля `gw.reserve` на каждый тест: сборка над подставными соседями (`_make.Rig`); долгие задачи
останавливаются после теста."""
from __future__ import annotations

from typing import Any, Callable, Iterator

import pytest

from ._make import Rig


@pytest.fixture()
def rig(tmp_path: Any) -> Iterator[Rig]:
    r = Rig(tmp_path)
    try:
        yield r
    finally:
        r.stop_tasks()


@pytest.fixture()
def make_rig(tmp_path: Any) -> Iterator[Callable[..., Rig]]:
    """Стенд с настройками теста: `make_rig(settings={...})`."""
    made: list[Rig] = []

    def _make(**kw: Any) -> Rig:
        r = Rig(tmp_path / f"r{len(made)}", **kw)
        made.append(r)
        return r
    yield _make
    for r in made:
        r.stop_tasks()

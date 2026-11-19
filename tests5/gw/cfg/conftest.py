"""Стенд модуля `gw.cfg` на каждый тест: сборка над подставными соседями (`_make.Rig`)."""
from __future__ import annotations

from typing import Any, Callable

import pytest

from ._make import Rig


@pytest.fixture()
def rig(tmp_path: Any) -> Rig:
    return Rig(tmp_path)


@pytest.fixture()
def make_rig(tmp_path: Any) -> Callable[..., Rig]:
    """Стенд с настройками теста: `make_rig(settings={...})`."""
    made: list[Rig] = []

    def _make(**kw: Any) -> Rig:
        r = Rig(tmp_path / f"r{len(made)}", **kw)
        made.append(r)
        return r
    return _make

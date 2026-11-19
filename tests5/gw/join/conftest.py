"""Тесты `gw.join`: стенд модуля — `_make.join_stand` над `_make.Scene` (обвязка, канал, смена ключей, участники)."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from tests5.kit import Stand

from ._make import Proc, Scene, join_stand


@dataclass
class W:
    st: Stand
    scene: Scene
    p: Proc


@pytest.fixture
def w(tmp_path) -> W:
    st, scene, p = join_stand(tmp_path / "join")
    return W(st, scene, p)

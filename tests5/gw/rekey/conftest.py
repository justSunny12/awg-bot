"""Тесты `gw.rekey`: стенд модуля — `_make.rekey_stand` над `_make.Scene` (обвязка, канал, вопросы, порт сопряжения)."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from tests5.kit import Stand

from ._make import Proc, Scene, rekey_stand


@dataclass
class W:
    st: Stand
    scene: Scene
    p: Proc


@pytest.fixture
def w(tmp_path) -> W:
    st, scene, p = rekey_stand(tmp_path / "rekey")
    return W(st, scene, p)

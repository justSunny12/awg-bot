"""Тесты `gw.upd`: стенд модуля — `_make.upd_stand` над `_make.Scene` (установка, смена ключей, канал); на выходе
теста долгая задача останавливается."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from tests5.kit import Stand

from ._make import STAND, Proc, Scene, installed_as, upd_stand


@dataclass
class W:
    st: Stand
    scene: Scene
    p: Proc
    mp: Any


@pytest.fixture
def w(tmp_path, monkeypatch) -> Any:
    st, scene, p = upd_stand(tmp_path / "upd")
    installed_as(monkeypatch, scene, STAND)
    made = W(st, scene, p, monkeypatch)
    yield made
    made.p.halt()

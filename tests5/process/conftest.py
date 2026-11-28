"""Общее тестов процесса агента: собранная роль и короткий каталог под сокеты.

Путь `tmp_path` под `--basetemp` очереди прогонов длиннее предела адреса Unix-сокета (на macOS — 104 знака), поэтому
сокеты живут в своём каталоге под `/tmp`, который тест убирает за собой.
"""
from __future__ import annotations

import shutil
import tempfile
from typing import Iterator

import pytest

from tests5.roles._make import Rig, assemble

ROLES = ("server", "gateway")


@pytest.fixture(params=ROLES)
def rig(request: pytest.FixtureRequest, tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role=request.param)


@pytest.fixture
def sockdir() -> Iterator[str]:
    here = tempfile.mkdtemp(prefix="awg", dir="/tmp")
    try:
        yield here
    finally:
        shutil.rmtree(here, ignore_errors=True)

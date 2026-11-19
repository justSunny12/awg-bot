"""Стенд модуля `gw.keep` на каждый тест: сборка над подставными соседями (`_make.Rig`)."""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Rig


@pytest.fixture()
def rig(tmp_path: Any) -> Rig:
    return Rig(tmp_path)

from __future__ import annotations

import pytest

from ._make import Rig, make


@pytest.fixture
def rig(tmp_path) -> Rig:
    return make(tmp_path)

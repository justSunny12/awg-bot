from __future__ import annotations

from typing import Iterator

import pytest

from ._make import Rig, make


@pytest.fixture
def inviter(tmp_path) -> Iterator[Rig]:
    """Сеанс-слушатель (пригласивший); тест — принявший."""
    rig = make(tmp_path, role="inviter")
    yield rig
    rig.halt()


@pytest.fixture
def acceptor(tmp_path) -> Iterator[Rig]:
    """Сеанс-клиент (принявший); тест — пригласивший."""
    rig = make(tmp_path, role="acceptor")
    yield rig
    rig.halt()

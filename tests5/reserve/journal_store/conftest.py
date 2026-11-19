from __future__ import annotations

import pytest

from ._make import Jst, make


@pytest.fixture
def main(tmp_path) -> Jst:
    """Хранилище сервера (сборка не гостя)."""
    return make(tmp_path, "main")


@pytest.fixture
def guest(tmp_path) -> Jst:
    """Хранилище гостевого экземпляра (`guest=True`)."""
    return make(tmp_path, "guest", guest=True)

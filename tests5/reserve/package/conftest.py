from __future__ import annotations

import pytest

from ._make import Rig, make


@pytest.fixture
def a(tmp_path) -> Rig:
    """Основа: пара есть, сессия жива, пользователи дома, ключи поколения 1, журнала нет."""
    return make(tmp_path, "a")


@pytest.fixture
def b(tmp_path) -> Rig:
    """Второй сервер: принимает пакет основы."""
    return make(tmp_path, "b")


@pytest.fixture
def aj(tmp_path) -> Rig:
    """Основа с журналом: захват включён, база — держатель эпохи."""
    return make(tmp_path, "aj", journal=True)

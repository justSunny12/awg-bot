"""Стенд экранов: сеть закрыта, как во всём `tests5/`, и попытка выйти в сеть — провал теста, даже если её
поймал и проглотил модуль агента (такт, сборка): снимок экрана не вправе зависеть от внешнего мира."""
from __future__ import annotations

import pytest

from tests5 import conftest as closed
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура


@pytest.fixture(autouse=True)
def _network_closed():
    closed._attempts.clear()
    yield
    left = list(closed._attempts)
    closed._attempts.clear()
    assert not left, "стенд пытался выйти в сеть: " + "; ".join(left)

"""Наблюдатели настроек, поднятые тестом, останавливаются после него."""
from __future__ import annotations

import pytest

from ._make import stop_watches


@pytest.fixture(autouse=True)
def _watches_stopped():
    yield
    stop_watches()

"""Стенд users: настоящие access и identity под ним, подставные исполнения `Dependents` в порядке слоёв."""
from __future__ import annotations

from typing import Any

import pytest

from ._make import People, dependents_journal


class World(People):
    """Стенд users и журнал исполнений `Dependents` (`w.leaving.of("profile_leaving")`)."""

    def __init__(self, tmp_path: Any) -> None:
        self.leaving, fakes = dependents_journal()
        super().__init__(tmp_path, upto="users", dependents=fakes)


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)

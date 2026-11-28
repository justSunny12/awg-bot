"""Сеть в тестах ролей закрыта так же, как во всём `tests5/`, но попытку выйти в сеть тест роли разбирает сам.

Роль собирает настоящие «сети наружу» модулей (GitHub, почта, резолвер, проба выхода): подменить их снаружи нечем.
Такт, который договор пометил сетевым (`Job.network`), вправе постучаться наружу — сокет всё равно отказывает
немедленно; такой тест забирает свои попытки из `network`. Любая попытка, которую тест не забрал, — провал, как
везде в `tests5/`.
"""
from __future__ import annotations

import pytest

from tests5 import conftest as closed


@pytest.fixture(autouse=True)
def _network_closed():
    closed._attempts.clear()
    yield
    left = list(closed._attempts)
    closed._attempts.clear()
    assert not left, "тест пытался выйти в сеть: " + "; ".join(left)


@pytest.fixture
def network() -> list[str]:
    """Попытки выйти в сеть с начала теста; тест, разрешивший их сетевому такту, очищает список сам."""
    return closed._attempts


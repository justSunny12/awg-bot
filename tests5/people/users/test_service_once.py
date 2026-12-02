"""Служебный профиль читается из базы один раз на процесс.

Цена ошибки: чтения устройств зовут `users.service()` на каждый ответ — без памяти каждый из них лишний
раз открывает снимок базы; запомненный отказ «служебного профиля нет» оставил бы процесс без него и после
шага старта.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.users import starts
from awgbot.agent.users.ops import Users
from awgbot.agent.users.store import Store
from tests5.kit import FakeClock, kernel_db, module_def


class Counted:
    """Подмена `Store.service` с подсчётом обращений к базе."""

    def __init__(self, store: Store) -> None:
        self.calls = 0
        self._real = store.service

    def __call__(self) -> int | None:
        self.calls += 1
        return self._real()


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """`Users` над чистой базой без шагов старта; соседи вызову `service()` не нужны."""
    kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(m) for m in ("access", "identity", "users")))
    store = Store(kernel)
    counted = Counted(store)
    monkeypatch.setattr(store, "service", counted)
    clock = FakeClock()
    users = Users(store, clock=clock.clock, identity=None, say=None, dependents=None)  # type: ignore[arg-type]
    return users, store, clock, counted


def test_the_refusal_before_the_start_step_is_not_remembered(bare):
    users, store, clock, counted = bare
    with pytest.raises(RuntimeError):
        users.service()
    with pytest.raises(RuntimeError):
        users.service()
    assert counted.calls == 2, "отказ запомнен: второй вызов не спросил базу"
    starts.service_profile(store, clock.clock)
    made = store.service()
    assert users.service() == made, "после шага старта отдан не заведённый служебный профиль"


def test_after_the_first_answer_the_base_is_not_read_again(bare):
    users, store, clock, counted = bare
    starts.service_profile(store, clock.clock)
    before = counted.calls
    first = users.service()
    assert counted.calls == before + 1
    assert [users.service() for _ in range(5)] == [first] * 5, "номер служебного профиля сменился"
    assert counted.calls == before + 1, "повторный вызов снова читает базу"


def test_the_stand_answers_the_same_service_profile(w):
    s = w.users.service()
    assert w.users.get(s).service is True
    assert w.users.service() == s

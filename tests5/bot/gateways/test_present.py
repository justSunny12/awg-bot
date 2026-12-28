"""Признак вкладки «🛰» (`bot/gateways/present.py`): есть шлюз или доступ через шлюзы развёрнут; не узнать — последний
известный.

Цена ошибки: доступ развёрнут, а раздел, где подключают первый шлюз, спрятан в «Настройках»; агент помолчал — вкладка
пропала под всеми экранами.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.bot.gateways import present
from awgbot.bot.store import meta, open_store

LOST = ConnectionError("DUMMY")


class _Agent:
    """Перечень слотов и доступ целиком; исключение — чтение отказало. `asked` — что спросили."""

    def __init__(self, slots: Any, provisioned: Any) -> None:
        self._slots, self._provisioned, self.asked = slots, provisioned, []

    def of(self, _api: Any, name: str) -> Any:
        return SimpleNamespace(list=self._list) if name == "slots" else SimpleNamespace(engine=self._engine)

    async def _list(self) -> Any:
        self.asked.append("slots")
        if isinstance(self._slots, Exception):
            raise self._slots
        return ["DUMMY"] * self._slots

    async def _engine(self) -> Any:
        self.asked.append("engine")
        if isinstance(self._provisioned, Exception):
            raise self._provisioned
        return SimpleNamespace(provisioned=self._provisioned)


@pytest.fixture
def db(tmp_path):
    got = open_store(tmp_path)
    yield got
    got.close()


@pytest.mark.parametrize("was", [False, True])
@pytest.mark.parametrize("slots, provisioned, want", [
    (1, False, True), (1, LOST, True), (0, True, True), (0, False, False), (LOST, True, True),
    (0, LOST, None), (LOST, False, None), (LOST, LOST, None),
])
async def test_the_tab_is_a_gateway_or_the_deployed_access_and_the_unknown_changes_nothing(db, slots, provisioned, want, was):
    meta.set_gateways(db, was)
    agent = _Agent(slots, provisioned)
    now = was if want is None else want
    assert await present.look(agent, db) is (now is not was)  # type: ignore[arg-type]
    assert meta.gateways(db) is now
    assert agent.asked == (["slots"] if slots == 1 else ["slots", "engine"]), "шлюз есть — о доступе не спрашивают"


@pytest.mark.parametrize("known", [False, True])
async def test_the_data_of_the_press_get_the_tab_even_when_the_store_already_knows(db, known):
    forgot: list[None] = []
    data = {"gateways": False, "gate": SimpleNamespace(forget=lambda: forgot.append(None))}
    meta.set_gateways(db, known)
    await present.changed(_Agent(0, True), db, data)  # type: ignore[arg-type]
    assert data["gateways"] is True and len(forgot) == (not known)

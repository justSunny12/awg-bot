"""Правка своего списка на шлюзе уходит серверу сразу — и когда шлюз один: канон своих
списков хранит сервер, он раздаст его шлюзу, который подключат позже.

Сверку, отправку и решение, куда уйдёт правка (хвост итога), ведёт агент — действие
`gw.own_sync` (таблица «выключено / нового нет / другого шлюза нет / нет связи / на связи» —
tests/integration/test_gw_screens_contract.py). Экран бота шлюза (handlers/gateway/gwlan) зовёт
его после каждой удачной правки и говорит его словом; неудачная правка серверу не уходит.

Цена ошибки: единственный шлюз молчит о правке до такта монитора — подключённый в эти
минуты второй шлюз получает канон без неё; хвост «применится на остальных шлюзах» у
единственного шлюза — обещание того, чего нет.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot.handlers.gateway import gwlan

pytestmark = pytest.mark.unit


def _agent(tail: str):
    calls: list[int] = []

    async def own_sync():
        calls.append(1)
        return tail
    return SimpleNamespace(gw=SimpleNamespace(own_sync=own_sync)), calls


@pytest.mark.parametrize("tail", ["", "online", "offline"])
async def test_a_successful_edit_is_sent_at_once_and_the_tail_is_the_agent_word(tail):
    agent, calls = _agent(tail)
    assert await gwlan._sync_tail(agent, True) == tail
    assert calls == [1], "правка не ушла серверу сразу"


async def test_a_failed_edit_sends_nothing():
    agent, calls = _agent("online")
    assert await gwlan._sync_tail(agent, False) == ""
    assert calls == [], "неудачная правка ушла на сверку"

"""Правка своего списка на шлюзе уходит серверу сразу — и когда шлюз один: канон своих
списков хранит сервер, он раздаст его шлюзу, который подключат позже.

Цена ошибки: единственный шлюз молчит о правке до такта монитора — подключённый в эти
минуты второй шлюз получает канон без неё; хвост «применится на остальных шлюзах» у
единственного шлюза — обещание того, чего нет.
"""
from __future__ import annotations

import pytest

from awgbot.bot.handlers.gateway import transit
from awgbot.runtime import linkclient

pytestmark = pytest.mark.unit


class _Services:
    def __init__(self, others):
        self.others = others

    def link_standby_known(self):
        return self.others


@pytest.fixture()
def wired(monkeypatch):
    seen = {"sent": 0, "changed": True, "active": True, "online": True}

    async def own_changed(services):
        seen["sent"] += 1
        return seen["changed"]

    async def own_info(services):
        return {"active": seen["active"]}

    monkeypatch.setattr(linkclient, "own_changed", own_changed)
    monkeypatch.setattr(linkclient, "online", lambda: seen["online"])
    monkeypatch.setattr(transit.pkg, "_own_info", own_info)
    return seen


async def test_a_single_gateway_sends_the_edit_at_once_and_adds_no_tail(wired):
    assert await transit._own_sync_tail(_Services(False), True, "") == ""
    assert wired["sent"] == 1, "правка не ушла серверу сразу"


@pytest.mark.parametrize("others", [True, None])
async def test_with_other_gateways_the_tail_says_where_the_edit_goes(wired, others):
    assert await transit._own_sync_tail(_Services(others), True, "") == "online"
    wired["online"] = False
    assert await transit._own_sync_tail(_Services(others), True, "") == "offline"
    assert wired["sent"] == 2


async def test_nothing_changed_means_no_tail(wired):
    wired["changed"] = False
    assert await transit._own_sync_tail(_Services(True), True, "") == ""
    assert wired["sent"] == 1


async def test_a_failed_edit_or_a_gateway_without_own_lists_sends_nothing(wired):
    assert await transit._own_sync_tail(_Services(True), False, "") == ""
    wired["active"] = False
    assert await transit._own_sync_tail(_Services(True), True, "") == ""
    assert wired["sent"] == 0

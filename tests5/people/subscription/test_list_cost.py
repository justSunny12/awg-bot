"""Список подписок администратора читает сроки и причины одним разом, а не по профилю.

Цена ошибки: `can_pause` на строку списка перечитывает срок, профиль и причины блокировки — около шести
запросов на профиль; либо список говорит «можно приостановить» там, где карточка профиля говорит «нельзя».
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.blocks.ops import Blocks
from awgbot.agent.subscription.store import Store
from awgbot.agent.users.ops import Users

from ._make import subscribed


@pytest.fixture
def counted(monkeypatch) -> dict[str, int]:
    calls = {"state": 0, "person": 0, "profile": 0, "profiles": 0}
    for cls, name in ((Store, "state"), (Users, "person"), (Blocks, "profile"), (Blocks, "profiles")):
        real = getattr(cls, name)

        def wrap(self: Any, *a: Any, _real: Any = real, _name: str = name) -> Any:
            calls[_name] += 1
            return _real(self, *a)
        monkeypatch.setattr(cls, name, wrap)
    return calls


def _four(w) -> dict[str, Any]:
    ps = {n: subscribed(w, 700 + i, "year", n) for i, n in enumerate(("free", "also", "reason", "paused"))}
    w.blocks.profile_put(ps["reason"], "paused", True)
    with w.as_(703):
        w.subscription.pause(ps["paused"], 3)
    return ps


def test_the_list_reads_no_term_nor_reasons_per_profile(w, counted):
    _four(w)
    for k in counted:
        counted[k] = 0
    w.subscription.list()
    assert (counted["state"], counted["person"], counted["profile"]) == (0, 0, 0), \
        "список перечитывает срок, профиль или причины на каждый профиль"
    assert counted["profiles"] <= 1


def test_the_list_says_what_the_card_says(w):
    ps = _four(w)
    got = {s.profile: s.can_pause for s in w.subscription.list()}
    assert got == {p: w.subscription.get(p).can_pause for p in got}, "список и карточка расходятся"
    assert got[ps["free"]] and got[ps["also"]]
    assert not got[ps["reason"]], "профилю с причиной «приостановлен» список разрешил приостановку"
    assert not got[ps["paused"]]

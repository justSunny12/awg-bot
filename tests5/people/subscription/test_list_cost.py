"""Список подписок администратора читает сроки и причины одним разом, а не по профилю.

Цена ошибки: `can_pause` на строку списка перечитывает срок, профиль и причины блокировки — около шести
запросов на профиль; либо список говорит «можно приостановить» там, где карточка профиля говорит «нельзя».
"""
from __future__ import annotations

from typing import Any

from ..sqlcount import traced
from ._make import subscribed


def _four(w, base: int = 700) -> dict[str, Any]:
    ps = {n: subscribed(w, base + i, "year", n) for i, n in enumerate(("free", "also", "reason", "paused"))}
    w.blocks.profile_put(ps["reason"], "paused", True)
    with w.as_(base + 3):
        w.subscription.pause(ps["paused"], 3)
    return ps


def test_the_list_costs_the_same_on_4_and_40_profiles(w, monkeypatch):
    _four(w)
    q = traced(monkeypatch)
    size = len(w.subscription.list())
    few = q.selects()
    for k in range(1, 10):
        _four(w, 700 + 10 * k)
    q.reset()
    got = w.subscription.list()
    assert len(got) == size + 36
    assert q.selects() == few, "список читает срок, профиль или причины на каждый профиль"


def _silent(w, tg: int) -> Any:
    """Профиль, который администратор тихо закрыл и приостановил."""
    p = subscribed(w, tg, "year", f"S{tg}")
    w.blocks.profile_block(p, "admin_silent")
    w.subscription.pause_admin(p, 5)
    return p


def test_the_list_costs_the_same_on_1_and_10_silently_paused_by_the_admin(w, monkeypatch):
    free = subscribed(w, 699, "year", "free")            # ему без причин блокировок не решить, можно ли приостановить
    silent = [_silent(w, 700)]
    q = traced(monkeypatch)
    w.subscription.list()
    one = q.selects()
    for k in range(1, 10):
        silent.append(_silent(w, 700 + k))
    q.reset()
    got = {s.profile: s.can_pause for s in w.subscription.list()}
    assert q.selects() == one, "список спрашивает вид приостановки на каждый тихо закрытый профиль"
    assert [got[p] for p in silent] == [False] * 10 and got[free]
    assert all(w.subscription.get(p).can_pause is False for p in silent)


def test_the_list_says_what_the_card_says(w):
    ps = _four(w)
    got = {s.profile: s.can_pause for s in w.subscription.list()}
    assert got == {p: w.subscription.get(p).can_pause for p in got}, "список и карточка расходятся"
    assert got[ps["free"]] and got[ps["also"]]
    assert not got[ps["reason"]], "профилю с причиной «приостановлен» список разрешил приостановку"
    assert not got[ps["paused"]]

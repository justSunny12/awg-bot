"""Перечень причин всех профилей (`blocks.profiles`) — запросами, число которых от числа приостановленных
профилей не зависит.

Цена ошибки: список подписок зовёт перечень на каждый показ — маска владельца, перечитанная на каждый
приостановленный профиль, стоит запроса на профиль; либо перечень расходится с карточкой профиля.
"""
from __future__ import annotations

from ..sqlcount import traced


def _paused(w, tg: int) -> int:
    p = w.user(tg)
    w.blocks.profile_put(p, "paused", True)
    return p


def test_profiles_cost_the_same_on_one_and_ten_paused(w, monkeypatch):
    _paused(w, 700)
    q = traced(monkeypatch)
    w.blocks.profiles()
    one = q.selects()
    for k in range(1, 10):
        _paused(w, 700 + k)
    q.reset()
    assert len([c for c in w.blocks.profiles() if "paused" in c.reasons]) == 10
    assert q.selects() == one, "маска владельца перечитывается на каждый приостановленный профиль"


def test_profiles_say_what_the_profile_card_says(w):
    plain = _paused(w, 700)
    silent = w.user(701)
    w.blocks.profile_block(silent, "admin_silent")
    w.blocks.profile_put(silent, "paused", True)
    w.ports["pauses"].admin.add(int(silent))
    loud = w.user(702)
    w.blocks.profile_block(loud, "admin_silent")
    w.blocks.profile_put(loud, "paused", True)
    got = {c.profile: (c.reasons, c.shown) for c in w.blocks.profiles()}
    for p in (plain, silent, loud):
        card = w.blocks.profile(p)
        assert got[p] == (card.reasons, card.shown), "перечень расходится с карточкой профиля"
    assert "paused" not in got[silent][1] and "paused" in got[loud][1]

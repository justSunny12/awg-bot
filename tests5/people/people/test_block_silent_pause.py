"""Тихая блокировка с приостановкой: настоящие подписки отвечают порту `blocks.Pauses`.

Цена ошибки: пользователь и держатель видят «подписка на паузе» под тихой блокировкой — она выдаёт себя;
администратор теряет вид приостановки; своя пауза владельца под тихой блокировкой пропадает с его
экранов; громкая блокировка прячет паузу; снятие блокировки начинает говорить там, где молчало.
"""
from __future__ import annotations

import pytest

from awgbot.agent.subscription.ops import Subscription


def _year(w, tg=700):
    p = w.user(tg)
    w.subscription.start(p, "year")
    return p


def _lent(w):
    p = _year(w)
    d = w.dev(p)
    return p, d, w.hand(d, 700, 800)


def _shown(w, p, d, holder):
    return {"profile": w.blocks.profile(p).shown,
            "devices": [c.shown for c in w.blocks.devices(p)],
            "device": w.blocks.device(d).shown,
            "held": [c.shown for c in w.blocks.held(holder)],
            "profiles": [c.shown for c in w.blocks.profiles() if c.profile == p]}


def _all(shown):
    return {"profile": shown, "devices": [shown], "device": shown, "held": [shown], "profiles": [shown]}


@pytest.mark.parametrize("days, mode", [(0, "admin_open"), (3, "admin_fixed")])
def test_a_silent_block_with_a_pause_hides_the_pause_from_every_read(w, monkeypatch, days, mode):
    p, d, holder = _lent(w)
    with w.as_(1):
        w.people.block(p, "admin_silent", days)
    asked: list[int] = []
    real = Subscription._admin_paused

    def counted(self, profile):
        asked.append(int(profile))
        return real(self, profile)
    monkeypatch.setattr(Subscription, "_admin_paused", counted)
    assert _shown(w, p, d, holder) == _all([])
    assert asked == [int(p)] * 5, "порт спрошен не по разу на чтение"
    assert w.profile_reasons(p) == ["admin_silent", "paused"] and w.reasons(d) == ["admin_silent", "paused"]
    assert w.subscription.get(p).pause.mode == mode, "администратор не видит вида приостановки"


def test_the_owner_pause_then_a_silent_block_with_a_pause_stays_visible(w):
    p, d, holder = _lent(w)
    with w.as_(700):
        w.subscription.pause(p, 3)
    with w.as_(1):
        w.people.block(p, "admin_silent", 3)
    assert w.subscription.get(p).pause.mode == "user"
    assert _shown(w, p, d, holder) == _all(["paused"])


def test_a_silent_block_then_the_owner_pause_stays_visible(w):
    p, d, holder = _lent(w)
    with w.as_(1):
        w.people.block(p, "admin_silent")
    with w.as_(700):
        w.subscription.pause(p, 3)
    assert w.subscription.get(p).pause.mode == "user"
    assert _shown(w, p, d, holder) == _all(["paused"])


@pytest.mark.parametrize("silent_too", [False, True])
def test_a_notified_block_with_a_pause_shows_the_pause(w, silent_too):
    p, d, holder = _lent(w)
    with w.as_(1):
        w.people.block(p, "admin_notified", 0)
        if silent_too:
            w.people.block(p, "admin_silent")
    assert _shown(w, p, d, holder) == _all(["admin_notified", "paused"])


def test_a_device_reason_does_not_reveal_the_hidden_pause(w):
    p = _year(w)
    d = w.dev(p)
    with w.as_(1):
        w.people.block(p, "admin_silent", 0)
        w.blocks.device_block(d, "admin_notified")
    assert w.blocks.device(d).shown == ["admin_notified"]
    assert w.blocks.profile(p).shown == []


def test_a_silent_unblock_lifts_everything_and_tells_nobody(w):
    p, d, holder = _lent(w)
    with w.as_(1):
        w.people.block(p, "admin_silent", 0)
    w.events("blocks").clear()
    w.events("subscription").clear()
    with w.as_(1):
        w.people.unblock(p, ["admin_silent"])
    assert w.profile_reasons(p) == [] and w.reasons(d) == []
    assert _shown(w, p, d, holder) == {"profile": [], "devices": [], "device": [], "held": [], "profiles": []}
    assert w.subscription.get(p).pause is None
    assert w.events("blocks").kinds() == [] and w.events("subscription").kinds() == [], \
        "снятие тихой блокировки сказало о себе"

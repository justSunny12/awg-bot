"""Блокировка профиля с приостановкой подписки и её снятие — одной транзакцией.

Цена ошибки: заблокированный администратором профиль тратит срок подписки, пока закрыт (приостановка не
поставлена); снятие блокировки оставляет приостановку — доступ не возвращается; снятие названной причины,
которой нет, снимает приостановку; приостановка владельца снимается чужой рукой; «тихая» блокировка
говорит пользователю; профиль администратора закрывается.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

BLOCKED = "evt_profile_blocked"


def _year(w, tg=700):
    p = w.user(tg)
    w.subscription.start(p, "year")
    return p


@pytest.mark.parametrize("days, mode", [(5, "admin_fixed"), (0, "admin_open")])
def test_block_with_a_pause_closes_and_pauses(w, days, mode):
    p = _year(w)
    d = w.dev(p)
    with w.as_(1):
        got = w.people.block(p, "admin_notified", days)
    assert "admin_notified" in got.reasons and got.changed is True
    assert set(w.profile_reasons(p)) == {"admin_notified", "paused"}
    assert set(w.reasons(d)) == {"admin_notified", "paused"}
    assert w.subscription.get(p).pause.mode == mode


def test_block_without_a_pause_leaves_the_term_running(w):
    p = _year(w)
    with w.as_(1):
        w.people.block(p, "admin_notified")
    assert w.subscription.get(p).pause is None and w.profile_reasons(p) == ["admin_notified"]


def test_a_profile_without_a_term_gets_no_paused_reason(w):
    p = w.user(700)
    with w.as_(1):
        w.people.block(p, "admin_silent", 0)
    assert w.profile_reasons(p) == ["admin_silent"], "подписке без срока поставлена приостановка"


def test_a_notified_block_tells_the_owner_and_the_pause_says_nothing_more(w):
    p = _year(w)
    with w.as_(1):
        w.people.block(p, "admin_notified", 3)
    got = w.events("blocks").of(BLOCKED)
    assert [(e.variant, e.to) for e in got] == [("profile_by_admin", (To("user", w.participant_of(p)),))]
    assert w.events("subscription").of("evt_subscription_paused") == [], "о приостановке сказано отдельно"


def test_a_silent_block_tells_nobody(w):
    p = _year(w)
    with w.as_(1):
        w.people.block(p, "admin_silent", 3)
    assert w.events("blocks").of(BLOCKED) == [] and w.events("subscription").kinds() == []


@pytest.mark.parametrize("which", ["admin", "service"])
def test_the_admin_and_the_service_profile_are_not_blocked(w, which):
    target = w.users.admin().id if which == "admin" else w.users.service()
    with w.as_(1), pytest.raises(ApiError) as e:
        w.people.block(target, "admin_notified", 0)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "admin_profile")
    assert w.blocks.profile(target).reasons == []


# ── снятие ───────────────────────────────────────────────────────────────────

def test_unblock_lifts_the_reasons_and_the_admin_pause(w):
    p = _year(w)
    d = w.dev(p)
    with w.as_(1):
        w.people.block(p, "admin_notified", 0)
        got = w.people.unblock(p, ["admin_notified"])
    assert got.reasons == [] and got.changed is True
    assert w.profile_reasons(p) == [] and w.reasons(d) == [], "доступ не вернулся после снятия блокировки"
    assert w.subscription.get(p).pause is None, "приостановка администратора пережила снятие блокировки"


def test_unblock_of_reasons_not_standing_changes_nothing(w):
    p = _year(w)
    w.subscription.pause_admin(p, 0)
    with w.as_(1):
        got = w.people.unblock(p, ["admin_notified"])
    assert got.changed is False
    assert w.subscription.get(p).pause.mode == "admin_open", "снята приостановка, хотя причин снимать не было"


def test_unblock_lifts_only_the_named_reasons(w):
    p = _year(w)
    with w.as_(1):
        w.people.block(p, "admin_notified", 0)
        w.people.block(p, "admin_silent")
        w.people.unblock(p, ["admin_silent"])
    assert set(w.profile_reasons(p)) == {"admin_notified"}
    assert w.subscription.get(p).pause is None


def test_unblock_leaves_the_owner_pause(w):
    p = _year(w)
    with w.as_(700):
        w.subscription.pause(p, 3)
    with w.as_(1):
        w.people.block(p, "admin_notified")
        w.people.unblock(p, ["admin_notified"])
    assert w.subscription.get(p).pause.mode == "user", "снятие блокировки сняло приостановку владельца"
    assert w.profile_reasons(p) == ["paused"]


def test_unblock_tells_the_holder_by_the_pause_rule_and_the_owner_once(w):
    p = _year(w)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    with w.as_(1):
        w.people.block(p, "admin_notified", 0)
    w.events("subscription").clear()
    w.events("blocks").clear()
    with w.as_(1):
        w.people.unblock(p, ["admin_notified"])
    hp = w.users.get(holder).participant
    told = [t for e in w.events("subscription").of("evt_subscription_resumed") for t in e.to]
    assert To("holder", hp) in told and not [t for t in told if t.role == "user"], \
        "о снятой приостановке владельцу сказала подписка (ему скажет снятие блокировки)"
    owner = [e for e in w.events("blocks").of("evt_profile_unblocked") if To("user", w.participant_of(p)) in e.to]
    assert len(owner) == 1

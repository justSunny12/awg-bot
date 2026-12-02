"""Срок и приостановка вокруг профиля и устройства: снятие профиля, устройство в закрытом профиле,
перевод устройства, подписка владельца глазами держателя.

Цена ошибки: удаление профиля отказывает из-за срока, отсрочки или приостановки (в 4.2.0 проходило
всегда) либо оставляет их новому профилю; новое устройство приостановленного или истёкшего профиля
выходит в сеть; переведённое устройство уносит истечение прежнего владельца или не получает приостановку
нового; срок и счёт приостановки «едут» с устройством к новому владельцу; держатель видит счёт
приостановки и отсрочку владельца.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import expire, subscribed


def test_a_removed_profile_takes_its_term_grace_and_pause_and_goes_through(w):
    p = subscribed(w, 700, "year")
    w.subscription.pause_admin(p, 3)
    assert w.users.remove(p) is True, "срок или приостановка помешали удалению профиля"
    with pytest.raises(ApiError) as e:
        w.subscription.get(p)
    assert e.value.data.get("why") == "no_profile"
    assert w.subscription.code_live() is False


def test_a_removed_paused_profile_leaves_no_live_code(w):
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 3)
        code = w.subscription.resume_code(p)
    w.users.remove(p)
    assert w.subscription.resume_by_code(code) is None and w.subscription.code_live() is False


@pytest.mark.parametrize("how", ["expired", "paused"])
def test_a_device_born_in_a_closed_profile_is_closed(w, how):
    p = subscribed(w, 700, "year")
    if how == "expired":
        expire(w, p)
    else:
        with w.as_(700):
            w.subscription.pause(p, 3)
    want = "expiry" if how == "expired" else "paused"
    assert w.reasons(w.dev(p, "New")) == [want], "устройство закрытого профиля вышло в сеть"


def test_a_moved_device_leaves_the_expiry_behind_and_takes_the_new_pause(w):
    old, live, paused = subscribed(w, 700, "week", "Old"), subscribed(w, 701, "year", "Live"), \
        subscribed(w, 702, "year", "Paused")
    a, b = w.dev(old, "A"), w.dev(old, "B")
    expire(w, old)
    with w.as_(702):
        w.subscription.pause(paused, 3)
    with w.as_(1):
        w.devices.move(a, live)
        w.devices.move(b, paused)
    assert w.reasons(a) == [], "переведённое устройство унесло истечение прежнего владельца"
    assert w.reasons(b) == ["paused"], "переведённое устройство не получило приостановку нового владельца"


def test_the_term_stays_with_the_profile_not_the_device(w):
    a, b = subscribed(w, 700, "year", "A"), subscribed(w, 701, "week", "B")
    d = w.dev(a)
    before = (w.subscription.get(a), w.subscription.get(b))
    with w.as_(1):
        w.devices.move(d, b)
    assert (w.subscription.get(a), w.subscription.get(b)) == before, "перевод устройства тронул сроки профилей"


def test_the_holder_sees_the_owner_terms_only(w):
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.subscription.pause_admin(p, 0)
    with w.as_(800):
        t = w.subscription.owner_terms(p)
    assert (t.profile, t.status, t.end, t.pause) == (p, "active", None, "admin_open")


def test_the_owner_terms_show_an_expiry_before_the_tick(w):
    p = subscribed(w, 700, "week")
    w.clock.shift(days=8)
    assert w.subscription.owner_terms(p).status == "expired"


def test_the_owner_terms_of_a_missing_profile_refuse(w):
    with pytest.raises(ApiError) as e:
        w.subscription.owner_terms(999)
    assert e.value.data.get("why") == "no_profile"

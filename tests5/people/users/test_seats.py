"""Число мест профиля и слово о нём владельцу.

Цена ошибки: владелец получает «число мест изменилось», когда оно не менялось, или о правке профиля
администратора; администратор, снявший галочку «уведомить», всё равно будит пользователя; место под
устройство превращает «без предела» в предел; слово о месте под устройство зовёт в «💳 Подписку».
"""
from __future__ import annotations

from awgbot.proto.eventq import To

from ._make import ref

EVT = "evt_profile_terms_changed"


def test_limit_put_tells_the_owner_the_before_and_after(w):
    p = w.user(700)
    w.users.limit_put(p, 2)
    w.events("users").clear()
    assert w.users.limit_put(p, 5).device_limit == 5
    got = w.events("users").of(EVT)
    assert [(e.variant, dict(e.fields)) for e in got] == \
        [("device_limit", {"profile": ref(p, "Ann"), "before": 2, "after": 5})]
    assert got[0].to == (To("user", w.participant_of(p)),), "слово о местах ушло не владельцу"
    assert got[0].actions != (), "у правки администратором пропала кнопка подписки"


def test_the_same_limit_says_nothing(w):
    p = w.user(700)
    w.users.limit_put(p, 2)
    w.events("users").clear()
    w.users.limit_put(p, 2)
    assert w.events("users").of(EVT) == [], "сказано об изменении, которого не было"


def test_without_notify_the_owner_hears_nothing(w):
    p = w.user(700)
    w.users.limit_put(p, 4, notify=False)
    assert w.users.get(p).device_limit == 4
    assert w.events("users").of(EVT) == []


def test_the_admin_profile_is_not_told_of_its_own_seats(w):
    adm = w.admin()
    w.users.limit_put(adm, 3)
    assert w.events("users").of(EVT) == [], "администратору сказано о правке его же профиля"


def test_a_pending_profile_has_nobody_to_tell(w):
    p = w.users.create("Ann", 1).profile.id
    w.users.limit_put(p, 3)
    assert w.users.get(p).device_limit == 3
    assert w.events("users").of(EVT) == []


def test_limit_raise_lifts_a_smaller_limit_and_tells_without_the_subscription_button(w):
    p = w.user(700)
    w.users.limit_put(p, 2, notify=False)
    assert w.users.limit_raise(p, 3, notify=True) == 3
    assert w.users.get(p).device_limit == 3
    got = w.events("users").of(EVT)
    assert [dict(e.fields) for e in got] == [{"profile": ref(p, "Ann"), "before": 2, "after": 3}]
    assert got[0].actions == (), "место под устройство зовёт в «💳 Подписку»"


def test_limit_raise_never_lowers_and_never_limits_no_limit(w):
    p = w.user(700)
    w.users.limit_put(p, 5, notify=False)
    assert w.users.limit_raise(p, 3, notify=True) == 5, "место под устройство уменьшило предел"
    q = w.user(701)
    assert w.users.get(q).device_limit == 0
    assert w.users.limit_raise(q, 3, notify=True) == 0, "«без предела» превратилось в предел"
    assert w.users.get(q).device_limit == 0
    assert w.events("users").of(EVT) == [], "сказано о месте, которое не менялось"


def test_limit_raise_without_notify_is_silent(w):
    p = w.user(700)
    w.users.limit_put(p, 1, notify=False)
    assert w.users.limit_raise(p, 2, notify=False) == 2
    assert w.events("users").of(EVT) == []

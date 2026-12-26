"""Доступ через шлюзы глазами людей: разрешение владельца, переключатели устройств, держатель, администратор,
устройства шлюзов, что видит владелец и что — администратор.

Цена ошибки: выдача не включает устройства профиля, и человек думает, что доступ не работает; отзыв стирает
переключатели, и после повторной выдачи всё включено заново против воли человека; держатель включает доступ
на устройстве, чей владелец его не получил; владелец правит переключатель устройства, которое отдал другу;
устройство в слоте шлюза размечается и уводит трафик шлюза в петлю; администратору приходится выдавать
доступ самому себе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing.model import DeviceSwitch, Grant
from awgbot.proto.errors import ApiError

from ._make import ON, ref, slot

GRANTED, REVOKED = "evt_regionalRouting_access_granted", "evt_regionalRouting_access_revoked"
TOLD = "routing.grants_told"


def _told(w) -> None:
    """Слово о разрешении — итогом, тактом к сроку минуту спустя (`test_routing_grants_told.py`)."""
    w.clock.shift(seconds=60)
    w.tick(TOLD)


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_a_grant_switches_on_every_device_of_the_profile_including_lent_ones(w):
    w.admin(1)
    p = w.user(700)
    a, b = w.dev(p, "A", as_=700), w.dev(p, "B", as_=700)
    w.hand(b, 700, 800)
    got = w.allow(p)
    assert got.profiles == [p]
    assert w.rt.device(a).on and w.rt.device(b).on, "выдача включила не все устройства профиля"
    assert w.rt.grant(p) == Grant(profile=p, allowed=True, implied=False)


def test_a_grant_is_told_to_the_owner_and_the_holders_of_lent_devices(w):
    w.admin(1)
    p = w.user(700)
    b = w.dev(p, "B", as_=700)
    w.hand(b, 700, 800)
    w.allow(p)
    _told(w)
    ev = w.events("routing").of(GRANTED)
    assert len(ev) == 1 and ev[0].fields["profile"] == ref(p, "Ann")
    to = {t.role for t in ev[0].to}
    assert {"user", "holder"} <= to, f"о выдаче не сказано владельцу и держателю: {ev[0].to}"


def test_a_repeated_grant_changes_nothing_and_says_nothing(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    _told(w)
    w.events("routing").clear()
    assert w.allow(p).profiles == []
    _told(w)
    assert w.events("routing").kinds() == [], "повторная выдача сказана снова"


def test_a_revoke_keeps_the_switches_and_a_new_grant_switches_every_device_on(w):
    """Отзыв переключателей не трогает; выдача — и повторная — включает все устройства профиля (договор
    `grants_put`, как в 4.2.0)."""
    w.admin(1)
    p = w.user(700)
    a, b = w.dev(p, "A", as_=700), w.dev(p, "B", as_=700)
    w.allow(p)
    _told(w)
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=b, on=False)])
    with w.as_(1):
        got = w.rt.grants_put([p], False)
    _told(w)
    assert got.profiles == [p] and w.events("routing").kinds()[-1] == (REVOKED, "")
    sw = w.rt.device(a)
    assert (sw.on, sw.allowed) == (True, False), "отзыв тронул переключатель"
    with w.as_(1):
        w.rt.grants_put([p], True)
    assert (w.rt.device(a).on, w.rt.device(b).on) == (True, True), "повторная выдача включила не все устройства"


def test_a_new_device_of_an_allowed_owner_is_on_before_and_after_the_sync(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    d = w.dev(p, "New", as_=700)
    assert w.rt.device(d).on is True, "чтение без строки сверки не отдало «владельцу разрешено»"
    w.tick("routing.sync")
    assert w.rt.device(d).on is True


def test_a_new_device_of_a_profile_without_a_grant_is_off(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    sw = w.rt.device(d)
    assert (sw.on, sw.allowed, sw.owner, sw.held, sw.gateway) == (False, False, p, False, False)


def test_the_admin_profile_is_allowed_without_a_grant(w):
    admin = w.admin(1)
    d = w.dev(admin, "Laptop", as_=1)
    assert w.rt.grant(admin).implied is True, "профилю администратора доступ — только выдачей"
    assert w.rt.device(d).allowed is True and w.rt.device(d).on is True


def test_the_subject_is_the_holder_and_the_permission_is_the_owners(w):
    w.admin(1)
    p = w.user(700)
    friend = w.user(800, "Bob")
    own, lent = w.dev(p, "Own", as_=700), w.dev(p, "Lent", as_=700)
    w.hand(lent, 700, 800)
    w.allow(p)
    mine = w.rt.subject(p)
    assert [s.device for s in mine.devices] == [own] and mine.lent == [lent], \
        "владелец управляет устройством, которое отдал"
    theirs = w.rt.subject(friend)
    assert [s.device for s in theirs.devices] == [lent], "держатель не видит удерживаемое устройство"
    assert theirs.devices[0].held is True and theirs.devices[0].owner == p and theirs.devices[0].allowed is True


def test_the_count_is_by_visible_entries_and_gateways_do_not_count(w):
    admin = w.admin(1)
    d1, d2 = w.dev(admin, "A", as_=1), w.dev(admin, "Gw", as_=1)
    w.devices.gateway_put(d2, True)
    sub = w.rt.subject(admin)
    assert [s.device for s in sub.devices if not s.gateway] == [d1]
    assert (sub.on, sub.total) == (1, 1), "устройство шлюза посчитано в доступе"


def test_a_switch_of_another_subject_is_denied_and_the_batch_writes_nothing(w):
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    mine, theirs = w.dev(p, "A", as_=700), w.dev(q, "B", as_=800)
    w.allow(p, q)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.rt.subject_put(p, [DeviceSwitch(device=mine, on=False), DeviceSwitch(device=theirs, on=False)])
    assert _why(e) == ("denied", "owner")
    assert w.rt.device(mine).on is True, "пачка записана частью до отказа"


def test_switching_on_without_the_owners_grant_is_refused_naming_the_device(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=True)])
    assert _why(e) == ("failed", "not_allowed") and e.value.data.get("device") == d


def test_a_device_in_a_gateway_slot_is_refused_naming_the_device(w):
    admin = w.admin(1)
    d = w.dev(admin, "Gw", as_=1)
    w.devices.gateway_put(d, True)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.subject_put(admin, [DeviceSwitch(device=d, on=True)])
    assert _why(e) == ("failed", "gateway") and e.value.data.get("device") == d
    assert w.rt.device(d).gateway is True


def test_a_missing_device_is_skipped_and_the_answer_is_how_many_changed(w):
    w.admin(1)
    p = w.user(700)
    a, b = w.dev(p, "A", as_=700), w.dev(p, "B", as_=700)
    w.allow(p)
    with w.as_(700):
        n = w.rt.subject_put(p, [DeviceSwitch(device=a, on=False), DeviceSwitch(device=b, on=True),
                                 DeviceSwitch(device=99999, on=False)])
    assert n == 1, "ответ — не число изменившихся"


def test_a_missing_device_card_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.rt.device(424242)
    assert _why(e) == ("failed", "no_device")


def test_grants_list_every_profile_but_the_service_one(w):
    admin = w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    w.allow(q)
    got = {g.profile: g for g in w.rt.grants()}
    assert set(got) >= {admin, p, q}
    assert w.users.service() not in got, "служебный профиль среди разрешений"
    assert (got[p].allowed, got[q].allowed) == (False, True)


def test_subjects_are_the_profiles_with_access(w):
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    w.dev(p, as_=700)
    w.dev(q, as_=800)
    w.allow(q)
    subs = {s.profile for s in w.rt.subjects()}
    assert q in subs and p not in subs


def test_the_switch_reaches_the_host_marking_set(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    w.tick("routing.sync")
    assert w.address(d) in w.route.addresses(), "включённое устройство не размечается на хосте"
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=False)])
    assert w.address(d) not in w.route.addresses(), "выключенное устройство ещё размечается"

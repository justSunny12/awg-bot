"""Достройка приглашения (`people/serves.py::Invites`): активация, «держатель стал владельцем», слова.

Цена ошибки: держатель, принявший своё приглашение, теряет переданные ему устройства или получает их
урезанными по местам; профиль-держатель остаётся висеть; следствия подписки прежнего владельца остаются
на переехавших устройствах; администратор узнаёт об активации, выключив это, или не узнаёт вовсе;
прежний владелец не узнаёт, что место освободилось; приглашение участнику со своим профилем
открывает второй профиль.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

ACTIVATED, UPGRADED = "evt_profile_invite_activated", "evt_profile_guest_upgraded"


class _Made:
    """Профиль от администратора и код его приглашения — заведение, затем выпуск."""

    def __init__(self, profile, code):
        self.profile, self.code = profile, code


def _create(w, name="New", limit=0, kind="year"):
    with w.as_(1):
        profile = w.people.create(name, limit, kind)
        return _Made(profile, w.users.invite(profile.id).code)


def test_activation_tells_the_admin_with_the_account(w):
    created = _create(w)
    with w.as_(700):
        w.identity.claim(created.code, "DUMMY-label", "")
    got = w.events("people").of(ACTIVATED)
    assert [(e.variant, {t.role for t in e.to}) for e in got] == [("plain", {"admin"})]
    assert got[0].fields["profile"]["id"] == created.profile.id
    assert "account" in got[0].fields


def test_activation_is_silent_when_switched_off(make):
    w = make(settings={"notifications.client_events.activation": False})
    created = _create(w)
    with w.as_(700):
        w.identity.claim(created.code, "", "")
    assert w.users.get(created.profile.id).state == "active"
    assert w.events("people").of(ACTIVATED) == []


def test_a_participant_with_his_own_profile_cannot_take_another(w):
    w.user(700, "Mine")
    created = _create(w)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.identity.claim(created.code, "", "")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "has_access")
    assert w.users.get(created.profile.id).state == "pending"
    assert w.identity.code_live("profile", created.profile.id), "отказ погасил приглашение"


def _held_two(w, donor_limit=2):
    """Владелец с двумя устройствами, оба переданы участнику 800 (у него — профиль-держатель)."""
    owner = w.user(700, "Donor")
    w.subscription.start(owner, "year")
    with w.as_(1):
        w.users.limit_put(owner, donor_limit, notify=False)
    a, b = w.dev(owner, "A"), w.dev(owner, "B")
    holder = w.hand(a, 700, 800)
    w.hand(b, 700, 800)
    return owner, a, b, holder


def test_the_holder_becomes_the_owner_of_every_lent_device(w):
    owner, a, b, holder = _held_two(w)
    created = _create(w, limit=1)                         # мест меньше, чем переехавших: «2 из 1» честно
    part = w.users.get(holder).participant
    with w.as_(800):
        w.identity.claim(created.code, "", "")
    target = created.profile.id
    assert {w.devices.get(a).profile, w.devices.get(b).profile} == {target}, \
        "переданное не переехало к новому владельцу"
    assert w.devices.get(a).holder is None and w.devices.get(b).holder is None
    assert w.users.get(target).participant == part, "участник держателя не стал владельцем"
    with pytest.raises(ApiError):
        w.users.get(holder)                               # профиль-держатель закрыт
    assert w.devices.seats(target).used == 2


def test_the_moved_devices_follow_the_new_owner_terms(w):
    owner, a, b, holder = _held_two(w)
    w.subscription.pause_admin(owner, 0)
    assert "paused" in w.reasons(a)
    created = _create(w)
    with w.as_(800):
        w.identity.claim(created.code, "", "")
    assert "paused" not in w.reasons(a) and "paused" not in w.reasons(b), \
        "переехавшие устройства несут приостановку прежнего владельца"


def test_the_upgrade_tells_the_admin_and_the_former_owner(w):
    owner, a, b, holder = _held_two(w)
    created = _create(w)
    w.events("people").clear()                            # активация профиля владельца при заведении стенда
    with w.as_(800):
        w.identity.claim(created.code, "", "")
    act = w.events("people").of(ACTIVATED)
    assert [e.variant for e in act] == ["guest_upgraded"]
    assert act[0].fields["donor"]["id"] == owner
    assert sorted(x["id"] for x in act[0].fields["moved"]) == sorted([a, b])
    up = w.events("people").of(UPGRADED)
    assert [e.to for e in up] == [(To("user", w.participant_of(owner)),)], "прежнему владельцу не сказано"
    assert (up[0].fields["used"], up[0].fields["limit"]) == (0, 2), "места прежнего владельца — не после переезда"


def test_the_holders_personal_list_goes_to_the_heir(w):
    owner, a, b, holder = _held_two(w)
    created = _create(w)
    with w.as_(800):
        w.identity.claim(created.code, "", "")
    assert (holder, "upgraded", created.profile.id) in [x for _, x in w.leaving.of("profile_leaving")], \
        "личный список держателя не передан наследнику"

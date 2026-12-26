"""Передача устройства кодом («устройство для друга»): держатель, его профиль, стороны и слова.

Цена ошибки: друг держит устройства двух владельцев (чьи условия на них действуют — не понять);
устройство передаётся администратору или самому владельцу; владелец не узнаёт, что друг принял
устройство; старый код передачи после перевыпуска ещё работает; переданное устройство передают дальше.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..users._make import key, ref, why


def test_the_claimer_becomes_the_holder_named_as_he_called_himself(w):
    p = w.user(700)
    d = w.dev(p)
    claimed = w.hand(d, 700, 800, label="Миша")
    got = w.devices.get(d)
    assert got.holder is not None and got.profile == p and got.handover is False
    hp = w.users.get(got.holder)
    assert (hp.kind, hp.name, hp.participant) == ("guest", "Миша", claimed.participant)


def test_an_unnamed_claimer_gets_an_empty_holder_name(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    assert w.users.get(w.devices.get(d).holder).name == "", "агент подставил слово вместо пустого имени"


def test_the_owner_hears_that_the_device_was_taken(w):
    p = w.user(700)
    d = w.dev(p)
    claimed = w.hand(d, 700, 800)
    got = w.events("devices").of("evt_device_handed_over")
    assert [dict(e.fields) for e in got] == [{"device": ref(d, "Phone"), "holder": ref(claimed.participant, "")}]
    assert got[0].to == (To("user", w.participant_of(p)),)
    assert w.signals(), "держатель получил устройство, а «кто я» не устарел"


def test_a_user_with_an_own_profile_holds_with_it(w):
    p = w.user(700)
    friend = w.user(800, "Bob")
    d = w.dev(p)
    w.hand(d, 700, 800)
    assert w.devices.get(d).holder == friend, "владельцу своего профиля заведён лишний держатель"


def test_the_admin_cannot_take_a_device(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        code = w.devices.handover(d).code
    with w.as_(1), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e) == ("failed", "admin")
    assert w.devices.get(d).holder is None and w.identity.code_live("holder", d), "отказ погасил код"


def test_the_owner_cannot_take_his_own_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        code = w.devices.handover(d).code
        with pytest.raises(ApiError) as e:
            w.identity.claim(code, "", "")
    assert why(e) == ("failed", "own_device")


def test_a_holder_keeps_devices_of_one_owner_only(w):
    a = w.user(700, "A")
    b = w.user(701, "B")
    da = w.dev(a)
    db = w.dev(b)
    w.hand(da, 700, 800)
    holder = w.devices.get(da).holder
    with w.as_(701):
        code = w.devices.handover(db).code
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e) == ("failed", "other_donor")
    assert e.value.data.get("profile") == a, "данные отказа не называют владельца уже переданных"
    assert w.devices.get(db).holder is None
    assert [h.device.id for h in w.devices.held(holder)] == [da]


def test_a_second_device_of_the_same_owner_goes_to_the_same_holder(w):
    p = w.user(700)
    d1, d2 = w.dev(p, "a"), w.dev(p, "b")
    w.hand(d1, 700, 800)
    w.hand(d2, 700, 800)
    assert w.devices.get(d1).holder == w.devices.get(d2).holder


def test_a_code_of_a_gone_device_opens_nothing(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        code = w.devices.handover(d).code
    w.devices.discard(d)
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e)[0] == "failed"


def test_handover_marks_the_device_and_a_new_code_kills_the_old(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        old = w.devices.handover(d).code
        assert w.devices.get(d).handover is True
        new = w.devices.handover(d).code
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(old, "", "")
    assert why(e) == ("failed", "code_unknown"), "прежний код передачи ещё работает"
    with w.as_(800):
        w.identity.claim(new, "", "")


def test_handover_regenerate_works_only_while_a_code_lives_at_the_owner(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.handover_regenerate(d)
    assert why(e) == ("failed", "no_handover")
    with w.as_(700):
        old = w.devices.handover(d).code
        new = w.devices.handover_regenerate(d).code
    assert new != old
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(old, "", "")
    assert why(e) == ("failed", "code_unknown")
    with w.as_(800):
        w.identity.claim(new, "", "")
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.handover_regenerate(d)
    assert why(e) == ("failed", "no_handover"), "код заново для устройства, которое уже у держателя"


def test_a_held_device_is_not_handed_over_again(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.handover(d)
    assert why(e) == ("failed", "held")


def test_a_gateway_or_keyless_device_is_not_handed_over(w):
    p = w.user(700)
    d = w.dev(p)
    w.devices.gateway_put(d, True)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.handover(d)
    assert why(e) == ("failed", "gateway")
    q = w.devices.quarantine(key(0x11), key(0x22), "192.0.2.50", "awg0")
    w.devices.move(q, p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.devices.handover(q)
    assert why(e) == ("failed", "no_key")


def test_a_device_put_into_a_slot_while_its_code_waited_is_not_taken(w):
    """Код выпущен, а устройство стало шлюзом: у друга осталось бы устройство, которое нельзя ни получить, ни снять."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        code = w.devices.handover(d).code
    w.devices.gateway_put(d, True)
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e) == ("failed", "target_gone") and w.devices.get(d).holder is None


# ── стороны ──────────────────────────────────────────────────────────────────

def test_held_lent_and_parties_name_both_sides(w):
    p = w.user(700, "Ann")
    d = w.dev(p)
    w.hand(d, 700, 800, label="Миша")
    holder = w.devices.get(d).holder
    held = w.devices.held(holder)
    assert [(h.device.id, h.owner.profile, h.owner.name) for h in held] == [(d, p, "Ann")]
    lent = w.devices.lent(p)
    assert [(x.device.id, x.holder.profile) for x in lent] == [(d, holder)]
    parties = w.devices.parties(d)
    assert (parties.device, parties.owner.profile, parties.holder.profile) == (d, p, holder)
    assert [b.subject for b in parties.owner.bindings] == ["700"]
    assert [b.subject for b in parties.holder.bindings] == ["800"]
    assert w.devices.owners(d).owner == p and w.devices.owners(d).holder == holder


def test_parties_of_a_missing_device_are_refused_and_owners_are_empty(w):
    with pytest.raises(ApiError) as e:
        w.devices.parties(4242)
    assert why(e) == ("failed", "no_device")
    o = w.devices.owners(4242)
    assert (o.owner, o.holder) == (None, None)


def test_whoami_of_the_holder_sees_the_held_device(w):
    """«Кто я» держателя — через исполнение `access.Owners` над записями устройств."""
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(800):
        who = w.access.whoami()
    assert "holder" in who.roles and [(h.device, h.owner) for h in who.held] == [(d, p)]

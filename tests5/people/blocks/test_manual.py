"""Ручная блокировка устройства и профиля: кто может, какую причину, кому сказать.

Цена ошибки: пользователь снимает блокировку администратора; о тихой блокировке узнаёт пользователь;
тот, кто сам заблокировал, получает уведомление о своём же действии; «доступ открыт» приходит, хотя
устройство ещё закрыто другой причиной; профиль администратора можно закрыть — и он теряет доступ к
серверу.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..users._make import ref, why

BLOCKED, UNBLOCKED = "evt_profile_blocked", "evt_profile_unblocked"


def _ev(w, kind):
    return [(e.variant, dict(e.fields), e.to) for e in w.events("blocks").of(kind)]


def test_the_owner_closes_his_device_with_user_and_the_holder_hears(w):
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    with w.as_(700):
        got = w.blocks.device_block(d, "user")
    assert (got.reasons, got.changed) == (["user"], True)
    assert w.closed() == {w.addr(d)}
    got = w.events("blocks").of(BLOCKED)
    assert [(e.variant, e.to) for e in got] == [("device_by_owner", (To("holder", w.participant_of(holder)),))]
    assert (got[0].fields.get("profile"), got[0].fields.get("device")) == (ref(p, "Ann"), ref(d, "Phone"))


def test_the_owner_closing_a_device_nobody_holds_hears_nothing(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.blocks.device_block(d, "user")
    assert _ev(w, BLOCKED) == [], "действующему сказано о его же действии"


@pytest.mark.parametrize("reason", ["admin_silent", "admin_notified"])
def test_a_user_cannot_set_an_admin_reason(w, reason):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.blocks.device_block(d, reason)
    assert why(e) == ("denied", "reason")
    assert w.reasons(d) == []


def test_the_admin_closing_a_user_device_tells_the_owner(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    got = w.events("blocks").of(BLOCKED)
    assert [(e.variant, e.fields.get("by_admin")) for e in got] == [("device_by_admin", True)]
    assert got[0].to == (To("user", w.participant_of(p)),)


def test_a_silent_admin_block_says_nothing(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(1):
        w.blocks.device_block(d, "admin_silent")
    assert w.events("blocks").emitted == [] and w.closed() == {w.addr(d)}


def test_the_holder_closing_tells_the_owner(w):
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    with w.as_(800):
        w.blocks.device_block(d, "user")
    got = w.events("blocks").of(BLOCKED)
    assert [(e.variant, e.to) for e in got] == [("device_by_holder", (To("user", w.participant_of(p)),))]
    assert got[0].fields.get("holder") == ref(holder, "")


def test_the_admin_on_his_own_device_acts_as_the_owner(w):
    adm = w.admin(1)
    with w.as_(1):
        d = w.devices.add(adm, "Laptop").id
        w.blocks.device_block(d, "user")
    assert w.events("blocks").emitted == []


def test_device_block_refuses_a_gateway_and_a_missing_device(w):
    d = w.dev(w.user(700))
    w.devices.gateway_put(d, True)
    with pytest.raises(ApiError) as e:
        w.blocks.device_block(d, "admin_silent")
    assert why(e) == ("failed", "gateway")
    with pytest.raises(ApiError) as e:
        w.blocks.device_block(4242, "admin_silent")
    assert why(e) == ("failed", "no_device")


def test_unblock_tells_only_when_nothing_is_left(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    w.blocks.device_put(d, "traffic_device", True)
    w.events("blocks").clear()
    with w.as_(1):
        got = w.blocks.device_unblock(d, ["admin_notified"])
    assert (got.reasons, got.changed) == (["traffic_device"], True)
    assert w.events("blocks").of(UNBLOCKED) == [], "«открыто», а устройство закрыто пределом"
    assert w.closed() == {w.addr(d)}


def test_unblock_of_all_manual_reasons_is_one_call_and_tells_the_owner(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
        w.blocks.device_block(d, "user")
        w.events("blocks").clear()
        got = w.blocks.device_unblock(d, ["admin_notified", "user", "admin_silent"])
    assert got.reasons == [] and w.closed() == set()
    assert [(e.variant, e.to) for e in w.events("blocks").of(UNBLOCKED)] == \
        [("device", (To("user", w.participant_of(p)),))]


def test_unblock_of_a_hidden_reason_says_nothing(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_silent")
        w.events("blocks").clear()
        w.blocks.device_unblock(d, ["admin_silent"])
    assert w.events("blocks").emitted == [] and w.closed() == set()


def test_the_holder_unblocking_tells_the_owner(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(800):
        w.blocks.device_block(d, "user")
        w.events("blocks").clear()
        w.blocks.device_unblock(d, ["user"])
    assert [e.variant for e in w.events("blocks").of(UNBLOCKED)] == ["device_by_holder"]


def test_a_user_cannot_lift_an_admin_reason(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    with w.as_(700):
        try:
            w.blocks.device_unblock(d, ["admin_notified"])
        except ApiError as e:
            assert (e.name, e.data.get("why")) == ("denied", "reason")
    assert w.reasons(d) == ["admin_notified"], "пользователь снял блокировку администратора"


# ── профиль ──────────────────────────────────────────────────────────────────

def test_profile_block_closes_the_profile_and_every_device_and_tells_owner_and_holders(w):
    p = w.user(700)
    a, b = w.dev(p, "a"), w.dev(p, "b")
    holder = w.hand(b, 700, 800)
    got = w.blocks.profile_block(p, "admin_notified")
    assert got.reasons == ["admin_notified"] and got.changed is True
    assert w.reasons(a) == w.reasons(b) == ["admin_notified"]
    assert w.closed() == {w.addr(a), w.addr(b)}
    by = {(e.variant, e.to) for e in w.events("blocks").of(BLOCKED)}
    assert by == {("profile_by_admin", (To("user", w.participant_of(p)),)),
                  ("device_by_admin", (To("holder", w.participant_of(holder)),))}


def test_the_holders_of_a_closed_profile_hear_by_admin_even_without_an_actor(w):
    """Профиль закрывает только администратор: держателю — «администратором» и у вызова без актора."""
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.blocks.profile_block(p, "admin_notified")
    held = [e for e in w.events("blocks").of(BLOCKED) if e.variant == "device_by_admin"]
    assert [(e.fields.get("device"), e.fields.get("by_admin")) for e in held] == [(ref(d, "Phone"), True)]


def test_a_device_block_without_an_actor_tells_both_sides_not_by_admin(w):
    """Вызов без актора — свой процесс: действует как администратор, но «администратором» не говорится."""
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    w.blocks.device_block(d, "admin_notified")
    got = w.events("blocks").of(BLOCKED)
    assert {(e.variant, e.fields.get("by_admin"), e.to) for e in got} == {
        ("device_by_admin", False, (To("user", w.participant_of(p)),)),
        ("device_by_admin", False, (To("holder", w.participant_of(holder)),))}


def test_a_device_unblock_without_an_actor_tells_both_sides_device(w):
    """Снятие без актора — свой процесс: говорить некому «от себя», поэтому «доступ открыт» слышат обе стороны —
    и владелец, и держатель, обычным вариантом `device`. Иначе одна из сторон остаётся с последним словом
    «закрыто», хотя устройство уже открыто."""
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    w.blocks.device_block(d, "admin_notified")
    w.events("blocks").clear()
    got = w.blocks.device_unblock(d, ["admin_notified"])
    assert got.reasons == [] and w.closed() == set()
    assert sorted([(e.variant, e.to) for e in w.events("blocks").of(UNBLOCKED)], key=repr) == sorted([
        ("device", (To("user", w.participant_of(p)),)),
        ("device", (To("holder", w.participant_of(holder)),))], key=repr), "без актора «открыто» сказано не обеим сторонам"


def test_a_silent_profile_block_says_nothing(w):
    p = w.user(700)
    w.dev(p)
    w.blocks.profile_block(p, "admin_silent")
    assert w.events("blocks").emitted == []


@pytest.mark.parametrize("which", ["admin", "service"])
def test_the_admin_and_the_service_profile_are_not_blocked(w, which):
    target = w.admin(1) if which == "admin" else w.users.service()
    with pytest.raises(ApiError) as e:
        w.blocks.profile_block(target, "admin_silent")
    assert why(e) == ("failed", "admin_profile")


def test_profile_block_of_a_missing_profile(w):
    with pytest.raises(ApiError) as e:
        w.blocks.profile_block(4242, "admin_silent")
    assert why(e) == ("failed", "no_profile")


def test_profile_unblock_lifts_only_named_standing_reasons(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.profile_block(p, "admin_silent")
    got = w.blocks.profile_unblock(p, ["admin_notified"])
    assert got.changed is False and w.reasons(d) == ["admin_silent"]
    w.events("blocks").clear()
    w.blocks.profile_unblock(p, ["admin_silent"])
    assert w.reasons(d) == [] and w.closed() == set()
    assert w.events("blocks").emitted == [], "сказано о снятии скрытой причины"


def test_profile_unblock_of_a_visible_reason_tells_owner_and_free_holders(w):
    p = w.user(700)
    a, b = w.dev(p, "a"), w.dev(p, "b")
    w.hand(b, 700, 800)
    w.blocks.profile_block(p, "admin_notified")
    w.blocks.device_put(b, "traffic_device", True)
    w.events("blocks").clear()
    w.blocks.profile_unblock(p, ["admin_notified"])
    assert [e.variant for e in w.events("blocks").of(UNBLOCKED)] == ["profile"], \
        "держателю сказано «открыто», а его устройство закрыто пределом"
    assert w.closed() == {w.addr(b)}
    _ = a


def test_profile_unblock_tells_the_owner_nothing_while_another_reason_stands(w):
    """Владельцу «открыто» — только когда на профиле не осталось ни одной причины."""
    p = w.user(700)
    w.dev(p)
    w.blocks.profile_block(p, "admin_notified")
    w.blocks.profile_put(p, "paused", True)
    w.events("blocks").clear()
    w.blocks.profile_unblock(p, ["admin_notified"])
    assert w.events("blocks").of(UNBLOCKED) == [], "владельцу сказано «открыто», а профиль приостановлен"

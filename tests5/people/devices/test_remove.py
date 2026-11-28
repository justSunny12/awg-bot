"""Снятие устройства всеми путями: пир, затем запись; строки соседей — `Lifecycle.device_leaving`; слова.

Цена ошибки: удаление отказывает «у соседа остались данные» (в 4.2.0 проходило всегда); после удаления
остаются причины блокировки и предел — и достаются следующему устройству с тем же адресом; запись
уходит, а пир остаётся в конфиге (у пользователя продолжает работать «удалённое» устройство); держатель
не узнаёт, что устройства больше нет, или узнаёт тот, кто сам его снял; удаление профиля упирается в
уже снятое устройство.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..users._make import ref, why
from ._make import MAIN

LAYERS = ("blocks.Lifecycle", "traffic.Lifecycle", "slots.Lifecycle", "routing.Lifecycle")


def test_remove_drops_the_peer_tells_every_lifecycle_and_takes_the_record(w):
    p = w.user(700)
    d = w.dev(p, "Phone")
    removed = w.devices.remove(d)
    assert (removed.device, removed.name, removed.profile, removed.holder) == (d, "Phone", p, None)
    assert w.wires.peers[MAIN] == {}, "пир снятого устройства остался в конфиге"
    assert w.life.of("device_leaving") == [(n, (d, True)) for n in LAYERS], "не все соседи убрали строки устройства"
    with pytest.raises(ApiError) as e:
        w.devices.get(d)
    assert why(e) == ("failed", "no_device")
    assert w.devices.seats(p).used == 0


def test_the_name_of_a_removed_device_is_kept_in_the_history(w):
    p = w.user(700)
    d = w.dev(p, "Phone")
    w.devices.remove(d)
    named = w.devices.names(["192.0.2.2"])
    assert [(n.address, n.name, n.archived) for n in named] == [("192.0.2.2", "Phone", True)], \
        "снимок снятого устройства не ушёл в историю"


def test_names_of_live_devices_are_not_archived(w):
    p = w.user(700)
    w.dev(p, "Phone")
    assert [(n.name, n.archived) for n in w.devices.names(["192.0.2.2"])] == [("Phone", False)]


def test_a_missing_device_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.devices.remove(4242)
    assert why(e) == ("failed", "no_device")


def test_a_device_in_a_gateway_slot_is_not_removed_directly(w):
    p = w.user(700)
    d = w.dev(p)
    w.devices.gateway_put(d, True)
    with pytest.raises(ApiError) as e:
        w.devices.remove(d)
    assert why(e) == ("failed", "gateway")
    assert w.devices.get(d).gateway is True and w.life.of("device_leaving") == []


def test_a_peer_the_host_did_not_let_go_keeps_the_record(w):
    p = w.user(700)
    d = w.dev(p)
    w.wires.refuse("drop")
    with pytest.raises(HostRefused):
        w.devices.remove(d)
    assert w.devices.get(d).id == d, "запись снята, а пир остался"
    assert w.life.of("device_leaving") == [], "соседи убрали строки устройства, которое осталось"


def test_a_failing_lifecycle_rolls_the_record_back(w):
    """Сбой исполнения откатывает запись целиком: устройство и его код остаются."""
    p = w.user(700)
    d = w.dev(p)
    fakes = dict(zip(LAYERS, w.binds["devices.lifecycle"].get()))
    fakes["traffic.Lifecycle"].reset("device_leaving").raises("device_leaving", RuntimeError("DUMMY"))
    with pytest.raises(RuntimeError):
        w.devices.remove(d)
    assert w.devices.get(d).id == d


def test_the_handover_code_dies_with_the_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        code = w.devices.handover(d).code
    w.devices.remove(d)
    assert not w.identity.code_live("holder", d), "код передачи снятого устройства жив"
    with w.as_(800), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e)[0] == "failed"


# ── кто снял и кому сказать ──────────────────────────────────────────────────

def test_the_holder_removing_tells_the_owner_with_his_seats(w):
    p = w.user(700, limit=3)
    d = w.dev(p)
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    w.events("devices").clear()
    with w.as_(800):
        w.devices.remove(d)
    got = w.events("devices").of("evt_device_removed")
    assert [(e.variant, dict(e.fields)) for e in got] == \
        [("by_holder", {"device": ref(d, "Phone"), "holder": ref(holder, ""), "used": 0, "limit": 3})]
    assert got[0].to == (To("user", w.participant_of(p)),)


def test_the_owner_removing_tells_the_holder(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    w.events("devices").clear()
    with w.as_(700):
        w.devices.remove(d)
    got = w.events("devices").of("evt_device_removed")
    assert [(e.variant, dict(e.fields)) for e in got] == \
        [("by_owner", {"device": ref(d, "Phone"), "owner": ref(p, "Ann")})]
    assert got[0].to == (To("holder", w.participant_of(holder)),)


@pytest.mark.parametrize("actor", [1, None], ids=["admin", "no_actor"])
def test_the_admin_or_a_call_without_an_actor_removing_tells_the_holder_by_admin(w, actor):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.events("devices").clear()
    with w.as_(actor):
        w.devices.remove(d)
    assert w.events("devices").kinds() == [("evt_device_removed", "by_admin")]


def test_a_device_without_a_holder_is_removed_silently(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.devices.remove(d)
    assert w.events("devices").of("evt_device_removed") == []


def test_removing_a_held_device_is_signalled(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    before = len(w.signals())
    w.devices.remove(d)
    assert len(w.signals()) > before, "держатель потерял устройство, а «кто я» не устарел"


# ── снятие в сценариях ───────────────────────────────────────────────────────

def test_remove_with_profile_tells_the_holder_profile_deleted_and_a_gone_device_is_none(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.events("devices").clear()
    got = w.devices.remove_with_profile(d)
    assert got is not None and got.device == d
    assert w.events("devices").kinds() == [("evt_device_removed", "profile_deleted")]
    assert w.devices.remove_with_profile(d) is None, "уже снятое устройство мешает удалению профиля"
    assert [n for n, _ in w.life.of("device_leaving")] == list(LAYERS)


def test_discard_takes_the_device_without_history_or_words(w):
    p = w.user(700)
    d = w.dev(p, "Phone")
    w.events("devices").clear()
    assert w.devices.discard(d) is True
    assert w.devices.of_profile(p) == [] and w.wires.peers[MAIN] == {}
    assert w.life.of("device_leaving") == [(n, (d, False)) for n in LAYERS], \
        "строки соседей остались после отката или соседям велено писать архив небывшего устройства"
    assert not [n for n in w.devices.names(["192.0.2.2"]) if n.archived], "откат оставил снимок в истории"
    assert w.events("devices").emitted == []


def test_discard_with_the_peer_stuck_keeps_the_record_and_is_false(w):
    p = w.user(700)
    d = w.dev(p)
    w.wires.refuse("drop")
    assert w.devices.discard(d) is False
    assert w.devices.get(d).id == d


def test_a_profile_with_devices_is_not_removed_by_users(w):
    p = w.user(700)
    d = w.dev(p)
    with pytest.raises(ApiError) as e:
        w.users.remove(p)
    assert why(e) == ("failed", "not_empty")
    w.devices.remove_with_profile(d)
    assert w.users.remove(p) is True


# ── исполнение `users.Dependents`: держатель уходит ──────────────────────────

def test_a_removed_holder_profile_returns_the_devices_to_the_owner(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    before = len(w.signals())
    assert w.users.remove(holder) is True, "удаление держателя упёрлось в переданное устройство"
    got = w.devices.get(d)
    assert (got.profile, got.holder) == (p, None), "держатель не снят с устройства"
    assert w.devices.held(holder) == []
    assert len(w.signals()) > before
    assert w.events("devices").of("evt_device_removed") == [], "держателю сказано о снятии устройства"


def test_the_other_dependents_hear_of_the_profile_after_devices(w):
    p = w.user(700)
    w.users.remove(p)
    assert [n for n, _ in w.leaving.of("profile_leaving")] == [
        "blocks.Dependents", "traffic.Dependents", "subscription.Dependents", "routing.Dependents"]

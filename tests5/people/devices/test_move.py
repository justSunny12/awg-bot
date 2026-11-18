"""Перевод устройства другому владельцу (`move`), переход держателя во владельцы (`rehome`), ключи.

Цена ошибки: устройство уходит в профиль-держатель (у него нет подписки — условия не действуют);
прежний держатель сохраняет рабочий конфиг устройства, которое у него забрали; «без предела» нового
владельца превращается в предел; перевод не дошёл, а ключи уже сменились — устройство без связи;
причины и строки соседей остаются от прежнего владельца.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..users._make import why
from ._make import MAIN


def _pub(w, d):
    return w.devices.secret(d).public_key


def test_move_gives_the_device_to_the_new_owner_and_tells_both(w):
    w.admin(1)
    a = w.user(700, "A", limit=2)
    b = w.user(701, "B", limit=2)
    d = w.dev(a)
    w.events("devices").clear()
    with w.as_(1):
        moved = w.devices.move(d, b)
    assert moved.device.profile == b and moved.device.holder is None
    assert (moved.donor.profile, moved.donor.used) == (a, 0) and (moved.recipient.profile, moved.recipient.used) == (b, 1)
    assert (moved.slot_added, moved.rekeyed, moved.holder) == (False, False, None)
    assert w.life.of("device_moved") == [(n, (d, a, "moved")) for n in
                                         ("blocks.Lifecycle", "traffic.Lifecycle", "routing.Lifecycle",
                                          "slots.Lifecycle")]
    kinds = {e.variant: e for e in w.events("devices").of("evt_device_reassigned")}
    assert set(kinds) == {"to", "from"}
    assert kinds["to"].to == (To("user", w.participant_of(b)),) and kinds["from"].to == (To("user", w.participant_of(a)),)
    assert w.signals()


def test_move_to_a_holder_profile_is_refused(w):
    a = w.user(700)
    d1 = w.dev(a, "x")
    d2 = w.dev(a, "y")
    w.hand(d1, 700, 800)
    holder = w.devices.get(d1).holder
    with pytest.raises(ApiError) as e:
        w.devices.move(d2, holder)
    assert why(e) == ("failed", "holder")
    assert w.devices.get(d2).profile == a


def test_move_of_a_gateway_device_is_refused(w):
    a, b = w.user(700), w.user(701, "B")
    d = w.dev(a)
    w.devices.gateway_put(d, True)
    with pytest.raises(ApiError) as e:
        w.devices.move(d, b)
    assert why(e) == ("failed", "gateway")


def test_move_without_a_seat_is_refused_and_add_slot_adds_one(w):
    a, b = w.user(700), w.user(701, "B", limit=1)
    w.dev(b)
    d = w.dev(a)
    with pytest.raises(ApiError) as e:
        w.devices.move(d, b)
    assert why(e) == ("failed", "no_seat")
    moved = w.devices.move(d, b, add_slot=True)
    assert moved.slot_added is True and w.users.get(b).device_limit == 2
    assert [e.variant for e in w.events("devices").of("evt_device_reassigned") if e.variant.startswith("to")] == \
        ["to_with_slot"]


def test_move_to_no_limit_never_makes_a_limit(w):
    a, b = w.user(700), w.user(701, "B", limit=0)
    d = w.dev(a)
    moved = w.devices.move(d, b, add_slot=True)
    assert w.users.get(b).device_limit == 0, "«без предела» превратилось в предел"
    assert moved.slot_added is False


def test_a_held_device_moved_to_a_third_profile_is_rekeyed_and_loses_its_holder(w):
    a, c = w.user(700, "A"), w.user(702, "C")
    d = w.dev(a)
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    old = _pub(w, d)
    moved = w.devices.move(d, c)
    assert (moved.rekeyed, moved.holder, moved.device.holder) == (True, holder, None)
    new = _pub(w, d)
    assert new != old and old not in w.wires.peers[MAIN] and w.wires.peers[MAIN].get(new) == "192.0.2.2", \
        "у прежнего держателя остался рабочий ключ"
    assert w.devices.held(holder) == []
    variants = [e.variant for e in w.events("devices").of("evt_device_reassigned")]
    assert "holder" in variants
    held_evt = next(e for e in w.events("devices").of("evt_device_reassigned") if e.variant == "holder")
    assert held_evt.to == (To("holder", w.participant_of(holder)),)


def test_a_failed_move_gives_the_old_keys_back(w):
    a, c = w.user(700, "A"), w.user(702, "C", limit=1)
    w.dev(c)
    d = w.dev(a)
    w.hand(d, 700, 800)
    old = _pub(w, d)
    with pytest.raises(ApiError):
        w.devices.move(d, c)                              # нет места — перевод не удался
    assert _pub(w, d) == old, "перевод не удался, а ключи сменились"
    assert w.wires.peers[MAIN].get(old) == str(w.devices.get(d).address), "в конфиге не прежний пир устройства"
    assert w.devices.get(d).holder is not None, "держатель снят непереведённого устройства"


def test_move_targets_are_owner_profiles_but_the_current_one(w):
    adm = w.admin(1)
    a = w.user(700, "b-user", limit=1)
    b = w.user(701, "A-user", limit=1)
    w.dev(b)
    d = w.dev(a, "x")
    w.hand(d, 700, 800)
    holder = w.devices.get(d).holder
    got = [(t.profile, t.free) for t in w.devices.move_targets(d)]
    assert got == [(adm, True), (b, False)], "куда перевести: не владельцы по порядку списка администратора"
    assert holder not in [t.profile for t in w.devices.move_targets(d)]
    assert w.users.service() not in [t.profile for t in w.devices.move_targets(d)]


def test_rehome_gives_the_device_to_its_holder_without_counting_seats(w):
    a = w.user(700, limit=0)
    d = w.dev(a)
    new_owner = w.users.create("Heir", 1).profile.id
    w.hand(d, 700, 800)
    w.devices.rehome(d, new_owner)
    got = w.devices.get(d)
    assert (got.profile, got.holder) == (new_owner, None)
    assert ("blocks.Lifecycle", (d, a, "rehomed")) in w.life.of("device_moved")


def test_rehome_does_not_count_seats(w):
    a = w.user(700)
    d1, d2 = w.dev(a, "x"), w.dev(a, "y")
    heir = w.users.create("Heir", 1).profile.id
    w.devices.rehome(d1, heir)
    w.devices.rehome(d2, heir)
    s = w.devices.seats(heir)
    assert (s.used, s.limit, s.free) == (2, 1, False), "«3 из 2» должно быть честным"


# ── ключи, имя, слот ─────────────────────────────────────────────────────────

def test_rekey_puts_a_new_peer_and_drops_the_old(w):
    d = w.dev(w.user(700))
    old = _pub(w, d)
    w.devices.rekey(d)
    new = _pub(w, d)
    assert new != old and w.wires.peers[MAIN] == {new: "192.0.2.2"}


def test_rekey_refused_by_the_host_gives_the_old_keys_back(w):
    d = w.dev(w.user(700))
    old = _pub(w, d)
    w.wires.refuse("put")
    with pytest.raises(HostRefused):
        w.devices.rekey(d)
    assert _pub(w, d) == old, "ключи сменились, а новый пир не встал"


def test_rekey_refuses_a_keyless_or_gateway_device(w):
    p = w.user(700)
    d = w.dev(p)
    w.devices.gateway_put(d, True)
    with pytest.raises(ApiError) as e:
        w.devices.rekey(d)
    assert why(e) == ("failed", "gateway")
    from ..users._make import key
    q = w.devices.quarantine(key(0x31), key(0x32), "192.0.2.60", MAIN)
    with pytest.raises(ApiError) as e:
        w.devices.rekey(q)
    assert why(e) == ("failed", "no_key")


def test_rename(w):
    d = w.dev(w.user(700), "Old")
    assert w.devices.rename(d, "New").name == "New" and w.devices.get(d).name == "New"


def test_gateway_put_marks_and_unmarks_and_a_missing_device_is_refused(w):
    d = w.dev(w.user(700))
    w.devices.gateway_put(d, True)
    assert w.devices.get(d).gateway is True
    w.devices.gateway_put(d, False)
    assert w.devices.get(d).gateway is False
    with pytest.raises(ApiError) as e:
        w.devices.gateway_put(4242, True)
    assert why(e) == ("failed", "no_device")


def test_of_profile_puts_gateway_devices_first_then_by_creation(w):
    p = w.user(700)
    a, b, c = w.dev(p, "a"), w.dev(p, "b"), w.dev(p, "c")
    w.devices.gateway_put(c, True)
    assert [d.id for d in w.devices.of_profile(p)] == [c, a, b]


def test_list_pages_by_number(w):
    p = w.user(700)
    ids = [w.dev(p, str(i)) for i in range(3)]
    first = w.devices.list(p, limit=2)
    assert [d.id for d in first.items] == ids[:2] and first.next is not None
    rest = w.devices.list(p, after=first.next, limit=2)
    assert [d.id for d in rest.items] == ids[2:] and rest.next is None


def test_admin_addresses_are_the_admin_devices(w):
    adm = w.admin(1)
    with w.as_(1):
        w.devices.add(adm, "Laptop")
    w.dev(w.user(700))
    assert w.devices.admin_addresses() == ["192.0.2.2"]


def test_wire_lists_every_record_with_its_public_key(w):
    p = w.user(700)
    d = w.dev(p)
    wire = w.devices.wire()
    assert [(x.device, x.profile, x.public_key, x.address, x.iface) for x in wire] == \
        [(d, p, _pub(w, d), "192.0.2.2", MAIN)]

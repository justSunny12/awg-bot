"""Исполнение портов `devices.Lifecycle` и `users.Dependents` у blocks: рождение, перевод, снятие.

Цена ошибки: новое устройство закрытого профиля успевает выйти в сеть до блокировки; после перевода
устройство несёт причины прежнего владельца (закрыто «за чужой долг») или теряет свою ручную блокировку;
адрес снятого заблокированного устройства остаётся закрытым и достаётся следующему устройству; удаление
профиля или устройства с причинами отказывает.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ..users._make import key
from ..devices._make import MAIN


def test_a_new_device_of_a_closed_profile_is_closed_before_its_peer(w):
    p = w.user(700)
    w.blocks.profile_block(p, "admin_notified")
    seen: list[set[str]] = []
    put = w.wires._put

    def spy(iface, pub, psk, address):
        seen.append(set(w.closed()))
        return put(iface, pub, psk, address)

    w.wires.port.reset("put").answer_with("put", spy)
    d = w.dev(p)
    assert w.reasons(d) == ["admin_notified"], "новое устройство закрытого профиля открыто"
    assert seen == [{w.addr(d)}], "пир встал раньше, чем закрылся адрес"


def test_a_new_device_gets_what_the_profile_hands_out(w):
    p = w.user(700)
    for r in ("expiry", "traffic_profile", "paused"):
        w.blocks.profile_put(p, r, True)
    w.blocks.profile_block(p, "admin_silent")
    d = w.dev(p)
    assert w.reasons(d) == ["expiry", "traffic_profile", "admin_silent", "paused"]


def test_a_quarantined_device_gets_nothing_from_the_service_profile(w):
    w.wires.foreign(key(0x61), "192.0.2.80")
    q = w.devices.quarantine(key(0x61), key(0x62), "192.0.2.80", MAIN)
    assert w.reasons(q) == [] and w.closed() == set()


def test_the_peer_refused_takes_the_closure_away_too(w):
    """Пир не встал — запись и строки соседей убираются: адрес не остаётся закрытым."""
    p = w.user(700)
    w.blocks.profile_put(p, "expiry", True)
    w.wires.refuse("put")
    try:
        w.dev(p)
    except Exception:                                     # noqa: BLE001 — отказ службы хоста, как есть
        pass
    assert w.closed() == set(), "откат добавления оставил закрытый адрес"


# ── перевод ──────────────────────────────────────────────────────────────────

def test_reasons_of_an_expired_owner_leave_with_the_move_to_a_live_one(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    w.blocks.profile_put(a, "expiry", True)
    d = w.dev(a)
    w.devices.move(d, b)
    assert w.reasons(d) == [] and w.closed() == set()


def test_an_open_device_moved_to_a_closed_owner_closes(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    w.blocks.profile_put(b, "paused", True)
    d = w.dev(a)
    w.devices.move(d, b)
    assert w.reasons(d) == ["paused"] and w.closed() == {w.addr(d)}


def test_own_reasons_of_the_device_stay(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    w.blocks.device_put(d, "traffic_device", True)
    w.blocks.device_put(d, "user", True)
    w.devices.move(d, b)
    assert w.reasons(d) == ["traffic_device", "user"]


def test_a_manual_reason_of_the_donor_profile_leaves_but_one_on_the_device_stays(w):
    w.admin(1)
    a, b = w.user(700, "A"), w.user(701, "B")
    d1, d2 = w.dev(a, "x"), w.dev(a, "y")
    w.blocks.profile_block(a, "admin_notified")
    w.devices.move(d1, b)
    assert w.reasons(d1) == [], "ручная причина прежнего профиля переехала с устройством"
    w.blocks.profile_unblock(a, ["admin_notified"])
    with w.as_(1):
        w.blocks.device_block(d2, "admin_notified")
    w.devices.move(d2, b)
    assert w.reasons(d2) == ["admin_notified"], "ручная блокировка самого устройства снята переводом"


def test_closed_to_closed_never_opens_the_address(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    w.blocks.profile_put(a, "expiry", True)
    w.blocks.profile_put(b, "traffic_profile", True)
    d = w.dev(a)
    addr = w.addr(d)
    before = len(w.drops.puts())
    w.devices.move(d, b)
    assert w.reasons(d) == ["traffic_profile"]
    assert all(addr in p["addrs"] for p in w.drops.puts()[before:]), "адрес открылся посреди перевода"


def test_the_same_reason_at_both_owners_stays(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    w.blocks.profile_put(a, "expiry", True)
    w.blocks.profile_put(b, "expiry", True)
    d = w.dev(a)
    w.devices.move(d, b)
    assert w.reasons(d) == ["expiry"] and w.addr(d) in w.closed()


def test_moved_to_the_service_profile_changes_nothing(w):
    a = w.user(700)
    w.blocks.profile_put(a, "expiry", True)
    d = w.dev(a)
    w.devices.move(d, w.users.service())
    assert w.reasons(d) == ["expiry"]


def test_rehomed_follows_only_the_subscription_of_the_new_owner(w):
    """Держатель стал владельцем: по новому владельцу — только срок и приостановка."""
    w.admin(1)
    a = w.user(700)
    d = w.dev(a)
    w.blocks.profile_put(a, "expiry", True)
    w.blocks.device_put(d, "expiry", True)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    heir = w.users.create("Heir", 0).id
    w.blocks.profile_put(heir, "paused", True)
    w.blocks.profile_put(heir, "traffic_profile", True)
    w.devices.rehome(d, heir)
    assert w.reasons(d) == ["admin_notified", "paused"]


def test_the_pair_follows_the_move_together(w):
    w.wires.window()
    w.window.open()
    a, b = w.user(700, "A"), w.user(701, "B")
    w.blocks.profile_put(b, "expiry", True)
    d = w.dev(a)
    given, original = w.devices.pair(d)               # `add` в окне отвечает двойником — записью, чей конфиг выдан
    w.devices.move(d, b)
    assert w.reasons(given.id) == w.reasons(original.id) == ["expiry"]
    assert w.closed() == {given.address, original.address}


# ── снятие ───────────────────────────────────────────────────────────────────

def test_a_removed_closed_device_opens_its_address_for_the_next_owner(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    addr = w.addr(d)
    w.devices.remove(d)
    assert w.closed() == set(), "осиротевшая блокировка закроет будущего владельца адреса"
    q = w.user(701, "B")
    d2 = w.dev(q)
    assert w.addr(d2) == addr and w.reasons(d2) == [] and w.closed() == set()


def test_removing_a_closed_pair_opens_both_addresses(w):
    """Удаление заблокированного устройства в окне переезда снимает блокировку обоих адресов."""
    w.wires.window()
    w.window.open()
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    given, original = w.devices.pair(d)               # снимаем двойником — записью, чей конфиг у человека
    assert w.closed() == {given.address, original.address}
    w.devices.remove(given.id)
    assert w.closed() == set()


def test_a_profile_with_reasons_is_removed(w):
    """Удаление проходит всегда: причины и эпизод профиля не мешают снятию строки профиля."""
    p = w.user(700)
    d = w.dev(p)
    w.blocks.profile_block(p, "admin_notified")
    w.devices.remove_with_profile(d)
    assert w.users.remove(p) is True
    assert w.blocks.profiles() == [] and w.closed() == set()


def test_discard_of_a_closed_new_device_opens_its_address(w):
    p = w.user(700)
    w.blocks.profile_put(p, "expiry", True)
    d = w.dev(p)
    assert w.devices.discard(d) is True
    assert w.closed() == set()


# ── принятый код передачи ────────────────────────────────────────────────────

def test_the_block_of_the_owner_is_lifted_when_the_friend_takes_the_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.blocks.device_block(d, "user")
        code = w.devices.handover(d).code
    assert w.reasons(d) == ["user"] and w.closed() == {w.addr(d)}, "код только выпущен — устройство ещё у владельца"
    with w.as_(800):
        w.identity.claim(code, "", "")
    assert w.reasons(d) == [] and w.closed() == set()


@pytest.mark.parametrize("where", ["device", "profile"])
@pytest.mark.parametrize("reason, said", [("admin_notified", "blocked"), ("admin_silent", "withheld")])
def test_what_the_admin_closed_is_not_handed_over_at_any_step(w, where, reason, said):
    p = w.user(700)
    d = w.dev(p)

    def refused(act, tg=700):
        with pytest.raises(ApiError) as e, w.as_(tg):
            act()
        assert (e.value.name, e.value.data) == ("failed", {"why": said})
    with w.as_(700):
        code = w.devices.handover(d).code
        w.blocks.device_block(d, "user")
    if where == "device":
        w.blocks.device_block(d, reason)
    else:
        w.blocks.profile_block(p, reason)
    refused(lambda: w.devices.handover(d))
    refused(lambda: w.devices.handover_regenerate(d))
    refused(lambda: w.identity.claim(code, "", ""), 800)
    assert w.devices.get(d).holder is None and w.reasons(d) == [reason, "user"], "отказ ничего не меняет"
    if where == "device":
        w.blocks.device_unblock(d, [reason])
    else:
        w.blocks.profile_unblock(p, [reason])
    with w.as_(800):
        w.identity.claim(code, "", "")                   # открыли — тот же код принимается
    assert w.devices.get(d).holder is not None and w.reasons(d) == []


def test_the_admin_is_told_of_the_silent_block_as_it_is(w):
    d = w.dev(w.user(700))
    w.blocks.device_block(d, "admin_silent")
    with pytest.raises(ApiError) as e:
        w.devices.handover(d)
    assert e.value.data == {"why": "blocked"}


def test_a_refused_claim_leaves_the_block_of_the_owner(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.blocks.device_block(d, "user")
        code = w.devices.handover(d).code
        with pytest.raises(ApiError):
            w.identity.claim(code, "", "")               # своё устройство не передают
    assert w.reasons(d) == ["user"]

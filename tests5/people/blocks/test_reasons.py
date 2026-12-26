"""Причины на устройстве и доступ его адреса в ядре: несколько причин, после коммита, отказ ядра.

Цена ошибки: снятие одной причины открывает устройство, закрытое ещё и другой; ядро закрывают до
записи — откат оставляет адрес закрытым без причины (у пользователя пропадает связь «ни за что»);
отказ службы хоста отменяет записанную блокировку; блокировка ложится только на одну запись пары
переезда; адрес устройства в слоте шлюза закрывается — и рвётся линк шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ..users._make import why


def test_a_reason_closes_the_address_and_a_repeat_changes_nothing(w):
    d = w.dev(w.user(700))
    assert w.blocks.device_put(d, "traffic_device", True) is True
    assert w.reasons(d) == ["traffic_device"] and w.closed() == {w.addr(d)}
    puts = len(w.drops.puts())
    assert w.blocks.device_put(d, "traffic_device", True) is False
    assert [p for p in w.drops.puts()[puts:] if set(p["addrs"]) != {w.addr(d)}] == [], "повтор поменял ядро"


def test_access_opens_only_when_the_last_reason_is_gone(w):
    d = w.dev(w.user(700))
    w.blocks.device_put(d, "traffic_device", True)
    w.blocks.device_put(d, "expiry", True)
    assert w.reasons(d) == ["expiry", "traffic_device"], "причины не в порядке перечня"
    w.blocks.device_put(d, "traffic_device", False)
    assert w.reasons(d) == ["expiry"] and w.addr(d) in w.closed(), "открыто при оставшейся причине"
    w.blocks.device_put(d, "expiry", False)
    assert w.reasons(d) == [] and w.closed() == set()


def test_hidden_reasons_are_not_shown(w):
    d = w.dev(w.user(700))
    w.blocks.device_put(d, "admin_silent", True)
    w.blocks.device_put(d, "user", True)
    c = w.blocks.device(d)
    assert (c.reasons, c.shown) == (["admin_silent", "user"], ["user"])


def test_a_gateway_device_takes_no_reason(w):
    d = w.dev(w.user(700))
    w.devices.gateway_put(d, True)
    assert w.blocks.device_put(d, "expiry", True) is False
    assert w.reasons(d) == [] and w.closed() == set(), "адрес устройства в слоте шлюза закрыт"


def test_a_missing_device_is_refused_by_the_read(w):
    with pytest.raises(ApiError) as e:
        w.blocks.device(4242)
    assert why(e) == ("failed", "no_device")


def test_the_core_is_touched_only_after_the_commit(w):
    """Откат транзакции вызывающего — ни причины, ни закрытого адреса."""
    d = w.dev(w.user(700))
    puts = len(w.drops.puts())
    with pytest.raises(RuntimeError):
        with w.kernel.tx(immediate=True):
            w.blocks.device_put(d, "expiry", True)
            raise RuntimeError("DUMMY: откат вызывающего")
    assert w.reasons(d) == [] and w.closed() == set()
    assert w.drops.puts()[puts:] == [], "ядро тронуто до коммита"


def test_a_refused_core_keeps_the_reason_and_the_sweep_closes_later(w):
    d = w.dev(w.user(700))
    w.drops.refuse("fw.drop_put")
    assert w.blocks.device_put(d, "expiry", True) is True, "отказ службы хоста стал отказом операции"
    assert w.reasons(d) == ["expiry"] and w.closed() == set()
    w.drops.heal()
    assert w.blocks.sync() >= 1
    assert w.closed() == {w.addr(d)}


def test_a_stale_generation_is_reread_and_put_again_keeping_foreign_addresses(w):
    d = w.dev(w.user(700))
    w.drops.accepted_from_outside(("203.0.113.9",))
    w.blocks.device_put(d, "expiry", True)
    assert w.closed() == {w.addr(d), "203.0.113.9"}, "чужой адрес списка снят или своя причина не легла"


def test_both_records_of_the_pair_close_and_open_together(w):
    w.wires.window()
    w.window.open()
    d = w.dev(w.user(700))
    given, original = w.devices.pair(d)               # `add` в окне отвечает двойником — записью, чей конфиг выдан
    w.blocks.device_put(d, "traffic_device", True)
    assert w.closed() == {given.address, original.address}
    assert w.reasons(original.id) == ["traffic_device"]
    w.blocks.device_put(original.id, "traffic_device", False)
    assert w.closed() == set() and w.reasons(d) == []


def test_devices_list_only_closed_devices(w):
    p = w.user(700)
    _a, b = w.dev(p, "a"), w.dev(p, "b")
    w.blocks.device_put(b, "user", True)
    assert [(c.device, c.reasons) for c in w.blocks.devices(p)] == [(b, ["user"])]


def test_closed_lists_closed_addresses_ascending_without_gateways(w):
    p = w.user(700)
    a, b, c = w.dev(p, "a"), w.dev(p, "b"), w.dev(p, "c")
    w.blocks.device_put(c, "expiry", True)
    w.blocks.device_put(a, "expiry", True)
    w.blocks.device_put(b, "expiry", True)
    w.devices.gateway_put(b, True)
    assert w.blocks.closed() == [w.addr(a), w.addr(c)], "закрытые адреса: не по возрастанию или со слотом шлюза"


def test_profile_put_writes_only_the_profile(w):
    p = w.user(700)
    d = w.dev(p)
    assert w.blocks.profile_put(p, "expiry", True) is True
    assert w.blocks.profile(p).reasons == ["expiry"]
    assert w.reasons(d) == [], "причина профиля сама разнеслась по устройствам"
    assert w.blocks.profile_put(p, "expiry", True) is False
    assert [c.profile for c in w.blocks.profiles()] == [p]
    assert w.blocks.profile_put(p, "expiry", False) is True and w.blocks.profiles() == []


def test_profile_reads_refuse_a_missing_profile(w):
    with pytest.raises(ApiError) as e:
        w.blocks.profile(4242)
    assert why(e) == ("failed", "no_profile")


def test_a_closed_device_that_becomes_a_gateway_is_opened(w):
    """Шлюз не блокируется ни одной причиной; закрытый раньше адрес сверка у шлюза не открыла бы никогда."""
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    w.blocks.device_put(d, "expiry", True)
    w.devices.gateway_put(d, True)
    assert w.reasons(d) == [] and w.closed() == set()
    w.devices.gateway_put(d, False)
    assert w.reasons(d) == []

"""Шаг слияния восстанавливаемой копии у записей устройств и договор «снять записи без пира».

Цена ошибки: устройство шлюза не встаёт или встаёт у чужого владельца; устройство копии на адресе шлюза
молча пропадает (без строки в итоге) или остаётся вторым на том же адресе; снятие записи копии в слоте до
строки слота говорит модулю слотов «слот снят»; слияние, не сложившееся на середине, оставляет полрезультата.
"""
from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from awgbot.agent import restore as entry
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.store import Store
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.merging import Lost
from tests5.fixtures.restore420 import scenarios as S
from tests5.kit.clock import FakeClock
from tests5.service.backups import _corpus as C

BY_KEY = "SELECT id, client_id, address, is_gateway FROM devices WHERE public_key = ?"


def _dev(path, key):
    got = C.rows(path, ("devices",), BY_KEY, (key,))
    return got[0] if got else None


def test_a_copy_device_on_the_address_of_a_moved_gateway_is_lost_with_a_line_and_gone(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_address_conflict"))
    assert got.m.lost == [Lost(device="Телефон", profile="Иван", profile_id=3, address="10.8.1.3")]
    assert _dev(got.result, S.key(2)) is None
    assert _dev(got.result, S.key(11))[2:] == ("10.8.1.3", 1)
    assert C.rows(got.result, ("devices_histories",), "SELECT COUNT(*) FROM devices_histories") == [(0,)]


def test_a_copy_row_with_the_same_key_takes_the_live_columns_in_place(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_same_key"))
    assert _dev(got.result, S.key(11)) == (11, 2, "10.8.1.11", 1)
    assert got.m.ids.get("device", "live", 11) == 11


def test_the_copy_row_of_the_slot_on_the_same_address_is_taken_by_the_move(tmp_path):
    sc = S.by_name("clean_device")
    live = replace(sc.live, devices=tuple(replace(d, address="10.8.1.10") if d.pub == S.key(11) else d
                                          for d in sc.live.devices))
    got = C.merge(tmp_path, sc, live=live)
    assert got.m.lost == []
    assert _dev(got.result, S.key(11)) == (10, 2, "10.8.1.10", 1), "запись копии слота не занята переносом"
    assert _dev(got.result, S.key(10)) is None


def test_the_other_copy_rows_of_the_slot_are_left_to_the_slots(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_device"))
    assert got.m.replaced == frozenset({10})
    assert _dev(got.result, S.key(10)) == (10, 2, "10.8.1.10", 1)
    assert C.rows(got.result, ("gateways",), "SELECT id, device_id FROM gateways") == [], \
        "строка слота копии дожила до шага устройств"


def _twin_of(path, key):
    got = C.rows(path, ("devices",), "SELECT twin_of FROM devices WHERE public_key = ?", (key,))
    return got[0][0] if got else "нет записи"


def _forget(path, tmp, device):
    kernel = Kernel(path)
    try:
        api = cast(devices_api.Api, entry.assemble(C.settings(tmp), kernel, FakeClock(C.NOW).clock).of("devices").api)
        with kernel.tx(immediate=True):
            return api.forget(device)
    finally:
        kernel.close()


def test_the_twin_of_the_copy_on_a_taken_place_is_unhooked_and_left_to_the_slots(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_copy_twin"))
    assert got.m.ids.pairs("device", "live") == [(2, 10)]
    assert 12 in got.m.replaced
    assert _twin_of(got.result, S.key(12)) is None, "двойник копии остался парой перенесённого устройства"
    _forget(got.result, tmp_path, 12)
    assert _dev(got.result, S.key(10)) == (10, 2, "10.8.1.10", 1), "снятие записи копии унесло перенесённое"


def test_a_live_twin_comes_with_its_pair_and_the_twin_of_the_copy_is_unhooked(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_copy_twin_other"))
    first = got.m.ids.get("device", "live", 2)
    assert _twin_of(got.result, S.key(12)) == first
    assert _twin_of(got.result, S.key(15)) is None


def test_an_address_conflict_with_the_twin_of_a_user_takes_off_only_the_twin(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_user_twin_address_conflict"))
    assert got.m.lost == [Lost(device="Телефон", profile="Иван", profile_id=3, address="10.8.1.11")]
    assert _dev(got.result, S.key(16)) is None
    assert _dev(got.result, S.key(2)) == (2, 3, "10.8.1.3", 0), "основная запись пользователя ушла с двойником"
    assert _dev(got.result, S.key(11))[2:] == ("10.8.1.11", 1)


def test_a_key_known_to_the_copy_with_the_address_of_the_slot_takes_the_slot_record(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_same_key_on_slot_address"))
    assert got.m.lost == []
    assert _dev(got.result, S.key(11)) == (10, 2, "10.8.1.10", 1)
    assert C.rows(got.result, ("devices",), "SELECT COUNT(*) FROM devices WHERE id = 11") == [(0,)]


def test_a_device_of_a_removed_slot_on_the_address_of_an_added_one_is_lost_without_a_second_removal(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_removed_added_address"))
    assert [x.device for x in got.m.lost] == ["Шлюз 1"]
    q = "SELECT key, value FROM st_slots WHERE key = 'gw_removed'"
    assert C.rows(got.result, ("st_slots",), q) == C.rows(tmp_path / "live.db", ("st_slots",), q), \
        "слот снят второй раз"
    q = "SELECT COUNT(*) FROM ev_outbox"
    assert C.rows(got.result, ("ev_outbox",), q) == C.rows(got.copy, ("ev_outbox",), q)


def test_forget_takes_off_one_record_and_unhooks_its_pair(tmp_path):
    twin = S.Device(12, S.key(12), 3, "Телефон", "10.8.1.12", "2026-11-01T10:00:00+03:00", iface="awg1",
                    twin=S.key(2))
    path = C.side_db(tmp_path / "db.db", replace(S.COPY, devices=S.COPY.devices + (twin,)))
    _forget(path, tmp_path, 2)
    assert _dev(path, S.key(2)) is None
    assert _twin_of(path, S.key(12)) is None


def test_the_whole_record_columns_are_only_the_known_ones(tmp_path):
    path = C.side_db(tmp_path / "db.db", S.COPY)
    kernel = Kernel(path)
    try:
        with pytest.raises(ValueError):
            Store(kernel).record_put(2, {"name": "x", "bogus": 1})
    finally:
        kernel.close()


def test_the_twin_of_a_moved_gateway_points_at_the_moved_first_record(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_twin"))
    first = got.m.ids.get("device", "live", 2)
    assert C.rows(got.result, ("devices",), "SELECT twin_of FROM devices WHERE public_key = ?",
                  (S.key(12),)) == [(first,)]


def test_on_the_same_line_only_the_name_of_the_same_row_out_of_the_slots_comes_from_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert C.rows(got.result, ("devices",), "SELECT name FROM devices WHERE id IN (2, 10) ORDER BY id") == \
        [("Телефон",), ("Шлюз 1",)]
    assert (2, 2) in got.m.ids.pairs("device", "copy")
    assert 10 not in dict(got.m.ids.pairs("device", "copy")), "запись слота сравнена как обычная"


def test_a_moved_device_without_the_admin_profile_fails_the_whole_merge(tmp_path):
    sc = S.by_name("foreign_device")
    live = replace(sc.live, devices=tuple(replace(d, profile=3) if d.pub == S.key(11) else d
                                          for d in sc.live.devices))
    with pytest.raises(Exception) as e:
        C.merge(tmp_path, sc, live=live)
    assert getattr(e.value, "why", None) == "merge"
    assert _dev(tmp_path / "result.db", S.key(11)) is None, "слияние оставило полрезультата"


def test_the_merge_steps_emit_no_events(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_address_conflict"))
    q = "SELECT COUNT(*) FROM ev_outbox"
    assert C.rows(got.result, ("ev_outbox",), q) == C.rows(got.copy, ("ev_outbox",), q)


def test_forget_takes_off_the_records_without_the_peer_the_archive_and_the_words(tmp_path):
    path = C.side_db(tmp_path / "db.db", S.COPY)
    kernel = Kernel(path)
    try:
        api = cast(devices_api.Api, entry.assemble(C.settings(tmp_path), kernel, FakeClock(C.NOW).clock)
                   .of("devices").api)
        with kernel.tx(immediate=True):
            assert api.forget(6) is not None                 # служба хоста отказала бы на снятии пира
            assert api.forget(99) is None
    finally:
        kernel.close()
    assert _dev(path, S.key(6)) is None
    for q in ("SELECT COUNT(*) FROM devices_histories", "SELECT COUNT(*) FROM ev_outbox",
              "SELECT COUNT(*) FROM block_device WHERE device_id = 6",
              "SELECT COUNT(*) FROM device_traffic WHERE device_id = 6"):
        assert C.rows(path, ("devices",), q) == [(0,)], q

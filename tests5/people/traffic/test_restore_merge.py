"""Шаг слияния восстанавливаемой копии у учёта: у перенесённых устройств — живые счётчики и предел, у
заведённого профиля администратора — живая квота; базы дельт опроса не переносятся.

Цена ошибки: расход шлюза за месяц — из копии (ложное исчерпание или его потеря); первая дельта опроса
после старта — от чужого отсчёта.
"""
from __future__ import annotations

from dataclasses import replace

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

Q = "SELECT traffic_limit, traffic_rx_month, traffic_tx_month FROM device_traffic WHERE device_id = ?"


def test_a_moved_device_takes_the_live_counters_in_place_of_those_of_the_copy(tmp_path):
    sc = S.by_name("foreign_same")
    copy = replace(S.COPY, devices=tuple(replace(d, rx=5, limit=1) if d.pub == S.key(10) else d
                                         for d in S.COPY.devices))
    live = replace(sc.live, devices=tuple(replace(d, rx=70, tx=7) if d.pub == S.key(10) else d
                                          for d in sc.live.devices))
    got = C.merge(tmp_path, sc, copy=copy, live=live)
    assert C.rows(got.result, ("device_traffic",), Q, (10,)) == [(0, 70, 7)]


def test_the_samples_of_the_poll_are_not_moved_and_those_of_the_copy_on_a_taken_place_are_dropped(tmp_path):
    def sample(copy, live):
        C.write(live, "INSERT INTO traffic_samples (device_id, last_rx, last_tx) VALUES (2, 9, 9)")
        C.write(copy, "INSERT INTO traffic_samples (device_id, last_rx, last_tx, public_key) VALUES (10, 5, 5, ?)",
                (S.key(10),))
        C.write(copy, "INSERT INTO rf_samples (device_id, last_up, last_dn) VALUES (10, 5, 5)")
        C.write(copy, "INSERT INTO traffic_samples (device_id, last_rx, last_tx) VALUES (3, 4, 4)")
    got = C.merge(tmp_path, S.by_name("foreign_same"), before=sample)
    assert got.m.ids.pairs("device", "live") == [(2, 10)]
    assert C.rows(got.result, ("traffic_samples",), "SELECT device_id FROM traffic_samples") == [(3,)], \
        "база опроса копии на занятом месте осталась"
    assert C.rows(got.result, ("rf_samples",), "SELECT COUNT(*) FROM rf_samples") == [(0,)]


def test_a_made_admin_profile_takes_its_live_quota_and_usage_of_removed_devices(tmp_path):
    def removed(copy, live):
        admin = "SELECT id FROM clients WHERE participant_id IN (SELECT participant_id FROM participant_roles)"
        C.write(live, f"INSERT INTO client_traffic (client_id, gone_rx_month) SELECT id, 55 FROM ({admin})")
    got = C.merge(tmp_path, S.by_name("clean_admin_not_in_copy"), before=removed)
    (_old, new), = got.m.ids.pairs("profile", "live", born=True)
    assert C.rows(got.result, ("client_quota",), "SELECT traffic_limit FROM client_quota WHERE client_id = ?",
                  (new,)) == [(777,)]
    assert C.rows(got.result, ("client_traffic",), "SELECT client_id, gone_rx_month FROM client_traffic") == [(new, 55)]


def test_a_made_admin_profile_takes_its_live_usage_of_removed_gateways(tmp_path):
    def removed(copy, live):
        admin = "SELECT id FROM clients WHERE participant_id IN (SELECT participant_id FROM participant_roles)"
        C.write(live, "INSERT INTO client_traffic (client_id, gone_gw_rx_month, gone_gw_tx_month, gone_gw_rf_rx_month, "
                      f"gone_gw_rf_tx_month) SELECT id, 55, 6, 7, 8 FROM ({admin})")
    got = C.merge(tmp_path, S.by_name("clean_admin_not_in_copy"), before=removed)
    (_old, new), = got.m.ids.pairs("profile", "live", born=True)
    assert C.rows(got.result, ("client_traffic",), "SELECT client_id, gone_gw_rx_month, gone_gw_tx_month, "
                  "gone_gw_rf_rx_month, gone_gw_rf_tx_month FROM client_traffic") == [(new, 55, 6, 7, 8)]


MARK = "SELECT slot_left_month FROM device_traffic WHERE device_id = ?"


def test_the_mark_of_a_moved_device_is_the_live_one(tmp_path):
    def left(copy, live):
        C.write(live, "UPDATE device_traffic SET slot_left_month = 1 WHERE device_id = 2")
    got = C.merge(tmp_path, S.by_name("foreign_same"), before=left)
    assert got.m.ids.pairs("device", "live") == [(2, 10)]
    assert C.rows(got.result, ("device_traffic",), MARK, (10,)) == [(1,)]


def test_a_device_whose_slot_was_removed_after_the_copy_is_marked_as_a_former_gateway(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_removed"))
    assert C.rows(got.result, ("devices",), "SELECT is_gateway FROM devices WHERE id = 10") == [(0,)]
    assert C.rows(got.result, ("device_traffic",), MARK, (10,)) == [(1,)]


def test_a_copy_record_on_the_place_of_a_current_slot_leaves_no_usage(tmp_path):
    """Шлюз этого слота считает живая база; расход записи копии, прибавленный снятым шлюзам, посчитался бы дважды."""
    copy = replace(S.COPY, devices=tuple(replace(d, rx=500) if d.pub == S.key(10) else d for d in S.COPY.devices))
    got = C.merge(tmp_path, S.by_name("clean_device"), copy=copy)
    assert C.rows(got.result, ("devices",), "SELECT COUNT(*) FROM devices WHERE id = 10") == [(0,)], \
        "запись копии на месте слота не снята — тест ничего не проверяет"
    assert C.rows(got.result, ("client_traffic",), "SELECT * FROM client_traffic") == []

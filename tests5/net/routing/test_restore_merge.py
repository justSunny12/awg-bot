"""Шаг слияния восстанавливаемой копии у доступа через шлюзы: разрешения, списки и переключатели совпавших
— из копии на той же линии; на другой — переключатели перенесённых записей, разрешение заведённого
слиянием профиля и живость текущих слотов живые, живость снятых после копии — прочь при любой второй базе.

Цена ошибки: после восстановления на том же сервере доступ через шлюзы человеку не тот, что он задал; на
новом — повторное «шлюз недоступен» о лежащем шлюзе и ни слова, когда он вернётся; слот с тем же номером,
заведённый потом, начинает с простоя снятого; шлюз и администратор этого сервера теряют свой доступ.
"""
from __future__ import annotations

import pytest

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

SLOT = "SELECT slot_id, up_streak, announced, down_since FROM routing_slot ORDER BY slot_id"
COPY_DOWN = [(1, 0, "1", "1763400000")]                   # живость слота 1 в описании копии
LIVE_UP = [(1, 3, "0", "")]                               # и живого сервера


def test_on_the_other_line_the_liveness_of_a_current_slot_is_live(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_same"))
    assert C.rows(got.copy, ("routing_slot",), SLOT) == COPY_DOWN
    assert C.rows(got.result, ("routing_slot",), SLOT) == LIVE_UP


def test_on_the_same_line_the_liveness_stays_live(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert C.rows(got.result, ("routing_slot",), SLOT) == LIVE_UP


def test_a_slot_restored_from_the_copy_keeps_its_liveness(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_restored"))
    assert C.rows(got.result, ("routing_slot",), SLOT) == COPY_DOWN


def test_without_the_live_base_a_current_slot_keeps_the_liveness_of_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("unreadable_same"))
    assert C.rows(got.result, ("routing_slot",), SLOT) == COPY_DOWN


@pytest.mark.parametrize("name", ["clean_removed", "foreign_removed", "unreadable_removed"])
def test_the_liveness_of_a_slot_removed_after_the_copy_goes_on_any_other_line(tmp_path, name):
    """В том числе без живой базы: снятый слот уходит раньше, чем решается, читается ли живая."""
    got = C.merge(tmp_path, S.by_name(name))
    assert C.rows(got.copy, ("routing_slot",), SLOT) == COPY_DOWN
    assert C.rows(got.result, ("routing_slot",), SLOT) == []
    assert C.rows(got.result, ("gateways",), "SELECT id FROM gateways") == []


def test_on_the_other_line_the_switch_of_a_moved_slot_record_is_live(tmp_path):
    def on(copy, live):
        C.write(live, "INSERT INTO routing_device (device_id, is_on) VALUES (2, 1)")   # шлюз живого
    got = C.merge(tmp_path, S.by_name("clean_same"), before=on)
    moved = got.m.ids.get("device", "live", 2)
    assert moved is not None
    assert C.rows(got.copy, ("routing_device",), "SELECT is_on FROM routing_device WHERE device_id = ?",
                  (moved,)) == []
    assert C.rows(got.result, ("routing_device",), "SELECT is_on FROM routing_device WHERE device_id = ?",
                  (moved,)) == [(1,)]


def test_on_the_other_line_the_grant_of_a_profile_made_by_the_merge_is_live(tmp_path):
    """Профиль администратора живого, которого в копии нет, заводится слиянием — с разрешением живого."""
    def grant(copy, live):
        C.write(live, "INSERT INTO routing_grant (profile_id, granted_at) VALUES (2, '2026-11-18T09:00:00+03:00')")
    got = C.merge(tmp_path, S.by_name("clean_admin_not_in_copy"), before=grant)
    made = [new for old, new in got.m.ids.pairs("profile", "live", born=True) if old == 2]
    assert made
    assert C.rows(got.result, ("routing_grant",), "SELECT profile_id FROM routing_grant WHERE profile_id = ?",
                  (made[0],)) == [(made[0],)]


def test_on_the_same_line_the_choices_of_the_matched_are_those_of_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert C.rows(got.result, ("routing_grant",), "SELECT profile_id FROM routing_grant") == [(3,)]
    assert C.rows(got.result, ("routing_domain",), "SELECT domain FROM routing_domain WHERE profile_id = 3 "
                  "ORDER BY domain") == [("example.net",), ("example.org",)]
    assert C.rows(got.result, ("routing_device",), "SELECT device_id, is_on FROM routing_device") == [(2, 1)]

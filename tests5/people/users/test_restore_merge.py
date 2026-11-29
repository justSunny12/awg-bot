"""Шаг слияния восстанавливаемой копии у профилей: на той же линии — заданное человеком из копии у той же
строки, на другой — профиль администратора для переносимых устройств слотов.

Цена ошибки: имя и предел мест другой строки, получившей тот же номер; устройство шлюза без владельца —
слияние не складывается; заведённый лишний профиль администратора.
"""
from __future__ import annotations

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

Q = "SELECT id, name, device_limit, kind, created_at FROM clients WHERE id = ?"


def test_the_same_row_takes_the_name_limit_and_kind_of_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert C.rows(got.result, ("clients",), Q, (3,)) == [(3, "Иван", 3, "owner", "2026-02-01T10:00:00+03:00")]
    assert (3, 3) in got.m.ids.pairs("profile", "copy")


def test_a_number_reused_by_another_row_keeps_the_live_values(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_reused_number"))
    assert C.rows(got.result, ("clients",), Q, (4,)) == [(4, "Ольга-2", 1, "owner", "2026-11-13T10:00:00+03:00")]
    assert 4 not in dict(got.m.ids.pairs("profile", "copy"))


def test_the_live_admin_profile_is_made_from_the_live_one_when_the_copy_has_none(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_admin_not_in_copy"))
    (old, new), = got.m.ids.pairs("profile", "live", born=True)
    assert old == 2
    assert C.rows(got.result, ("clients",), "SELECT name, created_at, activation_status FROM clients WHERE id = ?",
                  (new,)) == [("Администратор (новый)", "2026-11-18T09:00:00+03:00", "active")]


def test_the_admin_profile_of_the_copy_serves_when_the_live_admin_is_in_it(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_device"))
    assert got.m.ids.pairs("profile", "live") == [(2, 2)]
    assert got.m.ids.pairs("profile", "live", born=True) == []


def test_without_slots_to_move_no_admin_profile_is_looked_for(tmp_path):
    for name in ("foreign_removed", "clean_restored", "unreadable_same"):
        got = C.merge(tmp_path / name, S.by_name(name))
        assert got.m.ids.pairs("profile", "live") == [], name

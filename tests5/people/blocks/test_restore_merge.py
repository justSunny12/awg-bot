"""Шаг слияния восстанавливаемой копии у причин блокировки: у перенесённых устройств и заведённого профиля
администратора — живые причины.

Цена ошибки: шлюз, закрытый на этом хосте, открывается чужой историей копии (или наоборот); профиль
администратора, которого в копии не было, без своих причин.
"""
from __future__ import annotations

from dataclasses import replace

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C


def _mask(path, table, key, target):
    got = C.rows(path, (table,), f"SELECT reasons FROM {table} WHERE {key} = ?", (target,))
    return got[0][0] if got else 0


def test_a_moved_device_takes_the_live_reasons_in_place_of_those_of_the_copy(tmp_path):
    sc = S.by_name("foreign_same")
    copy = replace(S.COPY, devices=tuple(replace(d, block=2) if d.pub == S.key(10) else d for d in S.COPY.devices))
    got = C.merge(tmp_path, sc, copy=copy)
    moved = got.m.ids.get("device", "live", 2)
    assert moved == 10
    assert _mask(got.result, "block_device", "device_id", moved) == 0, "причины копии остались на шлюзе"


def test_the_live_reasons_of_a_moved_device_come_along(tmp_path):
    sc = S.by_name("clean_device")
    live = replace(sc.live, devices=tuple(replace(d, block=8) if d.pub == S.key(11) else d for d in sc.live.devices))
    got = C.merge(tmp_path, sc, live=live)
    assert _mask(got.result, "block_device", "device_id", got.m.ids.get("device", "live", 11)) == 8


def test_a_made_admin_profile_takes_its_live_reasons(tmp_path):
    sc = S.by_name("clean_admin_not_in_copy")
    live = replace(sc.live, profiles=tuple(replace(p, block=16) for p in sc.live.profiles))
    got = C.merge(tmp_path, sc, live=live)
    (_old, new), = got.m.ids.pairs("profile", "live", born=True)
    assert _mask(got.result, "block_profile", "profile_id", new) == 16


def test_the_rows_of_the_copy_are_otherwise_untouched_by_the_step(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_removed"))
    assert _mask(got.result, "block_profile", "profile_id", 2) == 0
    assert got.m.ids.pairs("device", "live") == []

"""Шаг слияния восстанавливаемой копии у подписок: у заведённого профиля администратора — живой срок.

Цена ошибки: профиль администратора, которого в копии не было, — с умолчанием срока вместо своего.
"""
from __future__ import annotations

from dataclasses import replace

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

Q = "SELECT period_start, period_end, period_kind, status FROM client_subscription WHERE client_id = ?"


def test_a_made_admin_profile_takes_its_live_term(tmp_path):
    sc = S.by_name("clean_admin_not_in_copy")
    term = S.Sub("2026-11-18T09:00:00+03:00", "2027-11-18T09:00:00+03:00", "year")
    live = replace(sc.live, profiles=tuple(replace(p, sub=term) for p in sc.live.profiles))
    got = C.merge(tmp_path, sc, live=live)
    (_old, new), = got.m.ids.pairs("profile", "live", born=True)
    assert C.rows(got.result, ("client_subscription",), Q, (new,)) == \
        [("2026-11-18T09:00:00+03:00", "2027-11-18T09:00:00+03:00", "year", "active")]


def test_the_terms_of_the_copy_profiles_stay_those_of_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_same"))
    assert C.rows(got.result, ("client_subscription",), Q, (3,)) == \
        [("2026-02-01T10:00:00+03:00", "2027-02-01T10:00:00+03:00", "year", "active")]

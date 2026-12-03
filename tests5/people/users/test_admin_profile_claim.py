"""Профиль администратора заводится в той же транзакции, где участник получил роль: принятый код «первый» и
участник установки — без перезапуска агента; повтор — тот же профиль; шаг старта на заведённом ничего не пишет.

Цена ошибки: назначенный кодом администратор до перезапуска агента остаётся без профиля — «📱 Мои устройства»
молча ничего не открывает; повторная доставка кода или шаг старта заводят ему второй профиль или будят
интерфейсы сигналом о смене доступа, которой не было.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import why


def _first(w, tg: int = 1):
    with w.as_("cli:root"):
        code = w.identity.admin_code("first").code
    with w.as_(tg):
        return code, w.identity.claim(code, "", "")


def _admin_profiles(w) -> list:
    return [p for p in w.users.list(limit=200).items if p.admin]


def test_the_first_code_gives_the_new_admin_a_profile_at_once(w):
    _, claimed = _first(w)
    admin = w.users.admin()
    assert admin is not None, "профиль администратора ждёт старта агента"
    assert (admin.participant, admin.admin, admin.state, admin.device_limit) == (claimed.participant, True, "active", 0)
    assert w.users.of_participant(claimed.participant).own == admin.id
    assert [p.id for p in _admin_profiles(w)] == [admin.id], "список профилей не видит профиль администратора"
    with w.as_(1):
        assert w.access.whoami().profile == admin.id, "«кто я» администратора — без профиля"


def test_a_repeated_delivery_of_the_code_leaves_one_profile(w):
    code, _ = _first(w)
    admin = w.users.admin()
    signals = len(w.signals())
    with w.as_(1), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e) == ("failed", "code_unknown")
    assert w.users.admin() == admin and len(_admin_profiles(w)) == 1, "повтор завёл второй профиль"
    assert len(w.signals()) == signals


def test_the_installer_participant_gets_the_profile_with_the_role(w):
    with w.as_("cli:root"):
        part = w.identity.admin_ensure()
    admin = w.users.admin()
    assert admin is not None and admin.participant == part.id, "участник установки без профиля"
    _, claimed = _first(w)
    assert claimed.participant == part.id
    assert w.users.admin() == admin and len(_admin_profiles(w)) == 1, "код «первый» завёл второй профиль"


def test_the_start_step_changes_nothing_once_the_profile_is_there(w):
    _first(w)
    admin = w.users.admin()
    signals = len(w.signals())
    assert w.start("users") == ("users.service_profile", "users.admin_profile")
    assert w.users.admin() == admin and len(_admin_profiles(w)) == 1
    assert len(w.signals()) == signals, "шаг старта сказал о смене доступа без перемены"


def test_add_code_does_not_touch_the_profile(w):
    _first(w)
    admin = w.users.admin()
    with w.as_(1):
        code = w.identity.admin_code("add").code
    with w.as_(2):
        assert w.identity.claim(code, "", "").change == "added"
    assert w.users.admin() == admin and len(_admin_profiles(w)) == 1

"""Имя профиля по умолчанию (`render/profile.title`): профиль администратора, заведённый ботом без имени, — слово
прежней версии; своё имя — как есть.

Цена ошибки: в шапке и на кнопке вместо имени администратора пустое место.
"""
from __future__ import annotations

from awgbot.render import profile


def test_a_nameless_profile_of_the_administrator_is_named_by_default():
    assert profile.title("", admin=True), "у профиля администратора без имени пустое имя"
    assert profile.title("", admin=False) == "", "профилю пользователя без имени придумано имя"


def test_an_own_name_is_shown_as_is():
    name = "Аня"
    assert profile.title(name, admin=True) == name
    assert profile.title(name, admin=False) == name
    assert profile.title("", admin=False) == ""

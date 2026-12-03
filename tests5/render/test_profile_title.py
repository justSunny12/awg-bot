"""Имя профиля по умолчанию (`render/profile.title`): профиль администратора, заведённый ботом без имени, — слово
прежней версии; своё имя — как есть.

Цена ошибки: в шапке и на кнопке вместо имени администратора пустое место.
"""
from __future__ import annotations

from awgbot.render import profile


def test_a_nameless_profile_of_the_administrator_is_named_by_default():
    assert profile.title("", admin=True) == "Администратор"


def test_an_own_name_is_shown_as_is():
    assert profile.title("Аня", admin=True) == "Аня"
    assert profile.title("Аня", admin=False) == "Аня"
    assert profile.title("", admin=False) == ""

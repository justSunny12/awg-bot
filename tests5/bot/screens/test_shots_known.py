"""Нумерация ленты после подготовки, кончившейся вводом под открытым диалогом: #1 — меню, которое стенд видел
живым после последнего нажатия подготовки, остальные служебные — по порядку выдачи у бота; бот, считающий живым
другое сообщение, — провал снимка, а не новая нумерация (иначе эталон подстроился бы под ошибку бота).
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit.shots import known_of


def test_no_open_dialog_numbers_nothing():
    assert known_of([], 102, 102) == ()


def test_the_menu_seen_after_the_last_press_is_first_and_the_rest_follow_in_issue_order():
    assert known_of([105, 102, 106, 107], 102, 102) == (102, 105, 106, 107)


def test_the_live_menu_of_the_bot_other_than_the_seen_one_fails_the_shot():
    with pytest.raises(AssertionError):
        known_of([102, 105, 106], 106, 102)


def test_without_a_press_in_the_preparation_the_issue_order_numbers():
    assert known_of([102, 105], None, None) == (102, 105)

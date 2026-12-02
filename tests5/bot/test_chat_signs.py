"""Подставной Telegram подписывает человека аккаунтом его чата: сообщения и нажатия приходят от того имени и
короткого имени, которые дал чату тест; не подписанный чат — прежнее «P» без короткого имени.

Цена ошибки: стенд экранов не может сыграть шаг, где имя на экране — подпись аккаунта, с которой человек
написал боту (держатель предъявил код), и обходит его действием мира.
"""
from __future__ import annotations

from tests5.bot._chat import telegram


def test_a_signed_chat_writes_and_presses_under_its_own_account():
    _bot, tg = telegram()
    tg.sign(5000, "Гена", "gena")
    said = tg.says(5000, "/start")
    assert (said.from_user.first_name, said.from_user.username) == ("Гена", "gena")
    mid = tg.post(5000, "меню")
    pressed = tg.press(5000, mid, "x")
    assert (pressed.from_user.id, pressed.from_user.first_name, pressed.from_user.username) == (5000, "Гена", "gena")


def test_an_unsigned_chat_keeps_the_default_account_and_signs_do_not_leak():
    _bot, tg = telegram()
    tg.sign(5000, "Гена")
    other = tg.says(1000, "/start")
    assert (other.from_user.first_name, other.from_user.username) == ("P", None)
    same = tg.says(5000, "/start")
    assert (same.from_user.first_name, same.from_user.username) == ("Гена", None)

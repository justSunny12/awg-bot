"""Форма кодов (`identity.model.purpose_of`, `admin_shaped`) и постоянные сроков и пределов.

Цена ошибки: бот, узнающий код по форме этого договора, принимает обычное сообщение за код (и тратит на
него попытку) или не узнаёт выданную ссылку; срок кода «первый» короче суток — код, выданный установщиком,
умирает до того, как администратор дошёл до Telegram.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity import model

BODY = "Ab3" + "x" * (model.CODE_BODY - 3)


@pytest.mark.parametrize("letter, purpose", [("C", "profile"), ("F", "holder"), ("A", "admin")])
def test_the_letter_names_the_purpose(letter, purpose):
    assert model.purpose_of(letter + BODY) == purpose


@pytest.mark.parametrize("text", [
    "", "A", "A" + BODY[:-1], "A" + BODY + "x", "Z" + BODY, "a" + BODY, "A" + BODY[:-1] + "-", "A" + BODY[:-1] + "ё",
    " A" + BODY,
], ids=["empty", "letter", "short", "long", "letter_z", "lower_letter", "dash", "cyrillic", "space"])
def test_text_not_in_the_form_has_no_purpose(text):
    assert model.purpose_of(text) is None


@pytest.mark.parametrize("value", [None, 12, b"A" + BODY.encode(), ["A" + BODY]])
def test_not_a_text_has_no_purpose(value):
    assert model.purpose_of(value) is None


def test_the_form_is_a_letter_and_eleven_signs_of_the_alphabet():
    assert model.CODE_BODY == 11 and model.PREFIX == {"profile": "C", "holder": "F", "admin": "A"}
    assert set(model.CODE_ALPHABET) == set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")


@pytest.mark.parametrize("text, shaped", [
    ("A" + BODY, True), ("  A" + BODY + "\n", True), ("C" + BODY, False), ("F" + BODY, False),
    ("A" + BODY + " ещё", False), ("привет", False), ("", False), (None, False),
])
def test_an_admin_code_is_known_by_its_form(text, shaped):
    assert model.admin_shaped(text) is shaped


def test_the_terms_and_limits():
    """Код «первый» — сутки, «добавить» и «заменить» — десять минут; пять неверных за десять минут."""
    assert model.ADMIN_FIRST_CODE_S == 86400
    assert model.ADMIN_CODE_S == 600
    assert (model.ADMIN_MISS_MAX, model.ADMIN_MISS_WINDOW_S) == (5, 600)
    assert model.TELEGRAM_MAX == 4
    assert model.SEEN_REFRESH_S == 86400

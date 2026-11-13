"""Форма кода — одна у агента и у бота: бот узнаёт код администратора по форме тем же правилом, каким
агент разбирает предъявленный код.

Цена ошибки: агент выпускает коды одной формы, а бот пропускает к разбору другую — первый
администратор свежей установки не может войти (его код от постороннего молча отброшен).
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity import codes, model
from awgbot.common import codeform

pytestmark = pytest.mark.unit

BODY = "a" * codeform.CODE_BODY
SAMPLES = [
    "A" + BODY, "C" + BODY, "F" + BODY, " A" + BODY + " ", "X" + BODY, "a" + BODY, "A" + BODY[:-1], "A" + BODY + "a",
    "A" + "-" * codeform.CODE_BODY, "A" + "ж" * codeform.CODE_BODY, "", None, 12, "A" + BODY[:-1] + " ",
]


def test_the_agent_takes_the_form_from_the_same_place():
    assert model.CODE_BODY is codeform.CODE_BODY and model.CODE_ALPHABET is codeform.CODE_ALPHABET
    assert model.PREFIX is codeform.PREFIX


@pytest.mark.parametrize("text", SAMPLES)
def test_the_purpose_is_the_same_on_both_sides(text):
    assert codes.purpose_of(text) == codeform.purpose_of(text)


@pytest.mark.parametrize("purpose", ["profile", "holder", "admin"])
def test_an_issued_code_is_recognised(purpose):
    code = codes.new_code(purpose)
    assert codeform.purpose_of(code) == purpose
    assert codeform.admin_shaped(code) is (purpose == "admin")


@pytest.mark.parametrize("text", SAMPLES)
def test_the_admin_shape_is_the_one_the_server_took_before(text, services):
    assert codeform.admin_shaped(text) is services.admin_code_shaped(text)

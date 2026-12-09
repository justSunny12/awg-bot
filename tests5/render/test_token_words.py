"""Слова события «новый токен бота не применён» у сервера (`evt_gateway_token_apply_failed`) — по коду причины.

Цена ошибки: администратор видит код провода вместо причины («…не применён: bot_refused»); незнакомый код
доходит до человека как есть.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.proto import events as ev
from awgbot.render import events

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}


def _shown(reason: str) -> str:
    tmpl = events.find(ev.evt_gateway_token_apply_failed, "", "admin")
    assert tmpl is not None
    return tmpl.marked({"slot": SLOT, "reason": reason}, TZ)


def test_a_refused_token_is_said_in_words_without_the_code():
    got = _shown("bot_refused")
    assert got == '⚠️ <a data-ref="slot:3">Дача</a>: новый токен бота не применён: Telegram не принял новый токен'


@pytest.mark.parametrize("code", ["unknown", "<b>x</b>"])
def test_an_unknown_code_gets_the_common_words_without_the_code(code):
    got = _shown(code)
    assert code not in got
    assert got == _shown("unknown"), "незнакомые коды — одни общие слова"
    assert got != _shown("bot_refused")


def test_a_refusal_of_the_host_service_has_its_own_words():
    got = _shown("host")
    assert "host" not in got
    assert got not in (_shown("unknown"), _shown("bot_refused")), "у отказа службы хоста — свои слова"

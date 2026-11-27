"""Самопроверка обвязки тестов модуля канала (`_make.py`): «бота нет», образцы токенов.

Цена ошибки: тест «без бота — не сбой» зелёный оттого, что «бот» обвязки отвечает, а не молчит.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.proto.errors import ApiError

from . import _make


def test_an_absent_bot_refuses_every_operation_of_its_port_as_unavailable():
    for op in ("identity", "ui_export"):
        absent = _make.Absent(telegram_api.Ui)
        with pytest.raises(ApiError) as e:
            getattr(absent, op)()
        assert e.value.name == "unavailable"
        assert absent.calls == [op]
    with pytest.raises(AttributeError):
        _make.Absent(telegram_api.Ui).nosuch


def test_the_token_samples_are_of_the_token_shape():
    for token in (_make.TOKEN, _make.OLD_TOKEN):
        assert re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token) and 20 <= len(token) <= 128

"""Самопроверка обвязки тестов модуля канала (`_make.py`): «бота нет», подставная пара, анонсы, образцы токенов.

Цена ошибки: тест «без бота — не сбой» зелёный оттого, что «бот» обвязки отвечает, а не молчит.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.proto.errors import ApiError

from . import _make


def test_an_absent_bot_refuses_every_operation_of_its_port_as_unavailable():
    for proto, op in ((telegram_api.TgExec, "poll_start"), (telegram_api.Ui, "identity")):
        absent = _make.Absent(proto)
        with pytest.raises(ApiError) as e:
            getattr(absent, op)()
        assert e.value.name == "unavailable"
        assert absent.calls == [op]
    with pytest.raises(AttributeError):
        _make.Absent(telegram_api.Ui).nosuch


def test_the_pairs_answer_by_the_contract():
    none = _make.no_pair()
    assert (none.paired(), none.serving()) == (False, False)
    p = _make.pair(serving=True)
    assert (p.paired(), p.serving()) == (True, True)
    p.poll_said("mine", "", "")
    assert p.calls_of("poll_said") == [{"word": "mine", "why": "", "url": ""}]


def test_the_fake_source_answers_by_asn_and_fails_on_word():
    ripe = _make.FakeRipe({1: ["203.0.113.0/24"]})
    assert ripe.announced(1, "u") == (["203.0.113.0/24"], "") and ripe.announced(2, "u") == ([], "")
    ripe.down = True
    prefixes, error = ripe.announced(1, "u")
    assert prefixes == [] and error, "недоступный источник неотличим от «анонсов нет»"


def test_the_token_samples_are_of_the_token_shape():
    for token in (_make.TOKEN, _make.OLD_TOKEN):
        assert re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token) and 20 <= len(token) <= 128

"""Слова модуля доступа через шлюзы у бота: причины отказа адреса — те же байты, что прежний слой брал у
разбора адреса; у каждой причины договора — свои слова и своя причина у разбора.

Таблица на образцах: адрес каждого вида разбирает тот же разбор, что у модуля агента; его фраза для
человека и слова бота по причине договора совпадают. Отказы пачки переключателей — словами реестра
отказов через `error_text` клиента агента.

Цена ошибки: итог «➕ Сайт» над агентом говорит не ту причину, что вчера, — или код вместо фразы;
две фразы под одной причиной — человек слышит не про свой адрес.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.routing import domains
from awgbot.agent.routing.model import DomainWhy
from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts.refusals import routing as words
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

# образец адреса каждого вида отказа разбора (пусто, кириллица без перевода, IP, длинное имя, не «имя.зона»,
# недопустимый символ, зона-число)
SAMPLES = {
    "empty": "...",
    "idna": "а" * 64 + ".рф",                         # метка длиннее предела IDNA
    "ip": "192.0.2.1",
    "too_long": ("a" * 60 + ".") * 5 + "ru",
    "format": "localhost",
    "chars": "bad_name.ru",
    "zone": "example.123",
}


@pytest.mark.parametrize("why", sorted(SAMPLES))
def test_the_reason_of_the_parse_and_the_bot_words_agree(why):
    accepted, rejected = domains.parse_entries(SAMPLES[why])
    assert accepted == []
    assert [(code, text) for _entry, text, code in rejected] == [(why, words.reason(why))]


def test_the_reserved_and_the_duplicate_words_are_the_ones_of_the_module():
    assert words.reason("reserved") == domains.DENIED_TEXT
    assert words.reason("duplicate") == domains.DUPLICATE_TEXT
    _accepted, rejected = domains.parse_entries("mail.example.org", denylist=["example.org"])
    assert [(code, text) for _e, text, code in rejected] == [("reserved", words.reason("reserved"))]


def test_every_reason_of_the_contract_has_its_own_words():
    reasons = typing.get_args(DomainWhy)
    assert set(words.REASONS) == set(reasons)
    assert len(set(words.REASONS.values())) == len(reasons), "две причины — одни слова"


@pytest.mark.parametrize("why", ["gateway", "not_allowed"])
def test_a_refused_batch_of_switches_speaks_the_unavailable_words(why):
    e = tag(ApiError("failed", {"why": why, "device": 3}), "routing.subject_put")
    assert errors.spoken(e)
    assert errors.error_text(e) == texts.ROUTING_UNAVAILABLE

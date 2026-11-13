"""Слова отказов предъявления кода у бота — те же байты, что говорил бот, когда отказ шёл через прежние
обёртки активации (`activate_client`, `activate_friend`) и их обработчики.

Таблица на образцах: каждая причина отказа `identity.claim` из `bot/texts/refusals/identity.py` →
прежние слова экрана; правило одного дарителя — с тем, что человек держит, и дарителем, которых бот
дочитал; без них — «такого кода нет». Выбор слов по пути (у незнакомца иной отказ — «такого кода
нет») и отказ при следовании — мимо слов экрана, словами отказа действий.

Цена ошибки: человек, чей код теперь предъявляет агент, слышит не то, что слышал вчера, — или
«внутреннюю ошибку» вместо причины.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.screens import claim as cl
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import identity as words
from awgbot.bot.texts.refusals.migration import AWAY
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

DONOR = SimpleNamespace(id=9, name="Вася", tg_name="Вася", tg_username="vasya", tg_id=7001)
HELD = [SimpleNamespace(name="Телефон"), SimpleNamespace(name="Ноутбук")]

OLD = {
    "code_unknown": texts.ACTIVATION_INVALID,
    "code_expired": texts.ACTIVATION_INVALID,
    "target_gone": texts.ACTIVATION_INVALID,
    "has_access": texts.ACTIVATION_ALREADY,
    "admin": texts.FRIEND_ALREADY_USER,
    "own_device": texts.OWN_DEVICE_CODE,
}


def _refused(why: str, **data: object) -> ApiError:
    return tag(ApiError("failed", {"why": why, **data}), words.OP)


@pytest.mark.parametrize("why", sorted(OLD))
def test_the_words_are_the_old_words_of_the_activation_screens(why):
    said = refusals.said("failed", {"why": why}, words.OP)
    assert said is not None and said.text == OLD[why] and said.markup
    assert errors.error_html(_refused(why)) == OLD[why]


def test_one_donor_rule_names_what_is_held_and_the_donor_as_before():
    said = refusals.said("failed", {"why": "other_donor", "profile": 9, "held": HELD, "donor": DONOR}, words.OP)
    assert said is not None and said.text == texts.friend_other_donor_refusal(HELD, DONOR)


def test_one_donor_rule_without_the_reads_is_the_no_such_code_words():
    said = refusals.said("failed", {"why": "other_donor", "profile": 9}, words.OP)
    assert said is not None and said.text == texts.ACTIVATION_INVALID


def test_every_reason_has_its_words_and_no_more():
    assert sorted(why for _op, why in words.WORDS) == sorted([*OLD, "other_donor", "reserve_away"])
    assert all(op == "identity.claim" for op, _why in words.WORDS)


@pytest.mark.parametrize("why, keep, want", [
    ("has_access", frozenset({"has_access"}), texts.ACTIVATION_ALREADY),
    ("has_access", frozenset(), texts.ACTIVATION_INVALID),
    ("own_device", frozenset({"admin"}), texts.ACTIVATION_INVALID),
    ("admin", frozenset({"admin"}), texts.FRIEND_ALREADY_USER),
    ("code_expired", frozenset(), texts.ACTIVATION_INVALID),
])
def test_a_path_keeps_its_own_reasons_and_says_no_such_code_for_the_rest(why, keep, want):
    assert cl.said(_refused(why), keep) == want


def test_a_refusal_while_following_is_not_for_the_activation_screen_but_has_words():
    e = _refused("reserve_away", peer="Beta")
    assert not cl.told(e) and cl.told(_refused("code_unknown"))
    assert not cl.told(tag(ApiError("denied", {"why": "not_telegram"}), words.OP))
    assert errors.error_line(e) == "⚠️ " + AWAY.format(name="Beta")

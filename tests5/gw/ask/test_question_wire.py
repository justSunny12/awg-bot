"""Вопрос шлюза на проводе: запись с полем варианта раздела проходит кодек каждого раздела, а запись, где вариант
не назван, назван дважды или не тот, кодек не пропускает ни при отправке, ни при разборе.

Цена ошибки: вопрос, который кодек не передаёт, бот шлюза не получит вовсе — человек не узнает, что сервер прислал
другое значение; вопрос без варианта или с чужим вариантом показывает не то, о чём спрашивают.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from awgbot.agent.gw.ask.model import ORDER, LinkQ, MailQ, Question
from awgbot.proto.codec import codec_of
from awgbot.proto.errors import ApiError

from ._make import question, what_of

pytestmark = pytest.mark.unit

CODEC = codec_of(Question)


def _round(q: Question) -> Question:
    return CODEC.dec(json.loads(json.dumps(CODEC.enc(q, "$"))), "$")


@pytest.mark.parametrize("section", ORDER)
def test_a_question_of_every_section_survives_the_wire(section):
    q = question(section)
    back = _round(q)
    assert back == q and type(back) is Question
    assert q.wire_problem() is None


BAD = {
    "no_variant": Question(section="link", server_print="0123456789abcdef"),
    "two_variants": replace(question("link"), mail=MailQ(parts=("box",))),
    "foreign_variant": Question(section="mail", server_print="0123456789abcdef", link=what_of("link")),
    "keep_as_link": Question(section="keep_dev", server_print="0123456789abcdef",
                             link=LinkQ(key_print="ab12 cd34", carries=False)),
}


@pytest.mark.parametrize("name", list(BAD))
def test_a_question_out_of_shape_is_not_sent(name):
    with pytest.raises(ApiError) as e:
        CODEC.enc(BAD[name], "$")
    assert e.value.name == "invalid" and e.value.data.get("why") == "shape", e.value.data


def _link_on_the_wire() -> dict:
    return json.loads(json.dumps(CODEC.enc(question("link"), "$")))


def _mail_variant() -> object:
    return json.loads(json.dumps(CODEC.enc(question("mail"), "$")))["mail"]


WIRE_BAD = {
    "no_variant": {"link": None},
    "two_variants": {"mail": "MAIL"},
    "foreign_variant": {"section": "mail"},
    "keep_as_link": {"section": "keep_dev"},
}


@pytest.mark.parametrize("name", list(WIRE_BAD))
def test_a_question_out_of_shape_is_not_taken_from_the_wire(name):
    wire = _link_on_the_wire()
    wire.update({k: (_mail_variant() if v == "MAIL" else v) for k, v in WIRE_BAD[name].items()})
    with pytest.raises(ApiError) as e:
        CODEC.dec(wire, "$")
    assert e.value.name == "invalid" and e.value.data.get("why") == "shape", e.value.data

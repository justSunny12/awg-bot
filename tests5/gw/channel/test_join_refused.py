"""Отказ сервера в сопряжении первым словом (`join_refused`): часть сопряжения шлюза получает его тело, сессия закрыта.

Цена ошибки: сервер отказал (неверный код, заявка закрыта), а часть сопряжения об этом не узнала — команда подключения
на шлюзе ждёт своего срока вместо отказа с причиной, а шлюз продолжает стучаться в закрытую заявку; отказ, принятый в
ответ на обычное приветствие, — работающий шлюз останавливает подключения и теряет связь с сервером.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from tests5.wire.gwchan import _make as words

PART = "gw.join"
FIELDS = {k: v for k, v in words.body("hello").items() if k in ("join", "eph", "host")}


def _asked(ch, *, pairing: bool = True):
    """Шлюз поздоровался (`pairing` — с полями сопряжения), сервер ещё молчит."""
    ch.scene.part(PART, ["join_eph", "join_refused"], hello=FIELDS if pairing else None)
    srv = ch.accept()
    assert ("join" in srv.hello().body) is pairing
    return srv


def _over(ch, srv) -> None:
    """Соединение закрыл шлюз; обработчик первого слова к этому времени уже отработал."""
    assert srv.peer.wait_closed() and srv.peer.gw_closed, "после первого слова сессия не закрыта"
    assert ch.scene.entries("opened") == [] and ch.api.state().online is False, "отказ открыл сессию"


@pytest.mark.parametrize("why", [*kinds.JOIN_WHY, "a_later_reason"])
def test_a_refusal_as_the_first_word_reaches_the_pairing_part_with_its_reason(ch, why):
    """И с причиной, которой этот шлюз ещё не знает: её назвал сервер новее."""
    srv = _asked(ch)
    srv.raw_word("join_refused", {"nonce": envelope.nonce_b64(srv.nonce), "why": why})
    _over(ch, srv)
    got = ch.scene.words(PART)
    assert [(kind, body["why"]) for kind, body in got] == [("join_refused", why)], got


@pytest.mark.parametrize("body", [{}, {"why": 5}, {"why": "Code"}, {"why": ""}],
                         ids=["no_reason", "number", "capital", "empty"])
def test_a_refusal_out_of_form_does_not_reach_the_part(ch, body):
    srv = _asked(ch)
    srv.raw_word("join_refused", body)
    _over(ch, srv)
    assert ch.scene.words() == [], "слово не по форме дошло до части сопряжения"


def test_a_refusal_to_a_plain_hello_is_not_a_word_for_the_part(ch):
    """Сопряжения шлюз не просил: отказ ему не адресован."""
    srv = _asked(ch, pairing=False)
    srv.say("join_refused", {"why": "gone"})
    _over(ch, srv)
    assert ch.scene.words() == [], "отказ без сопряжения дошёл до части — она остановила бы подключения"

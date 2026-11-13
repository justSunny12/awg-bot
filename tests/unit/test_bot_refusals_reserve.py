"""Слова отказов кнопок хода резерва (bot/texts/refusals/reserve.py) — те же, что говорили прежние
обработчики.

- отказ тела словами (`failed{why: refused}`): всплывашка — та же, что прежняя всплывашка с текстом
  отказа тела (заглавная первая буква, предел длины), и для размеченного отказа (разметка снята);
- возврат записи гостю: «кнопка устарела» и «нет связи с гостевым экземпляром» — прежние строки;
  просьба гостя о возврате без канала — прежняя строка;
- иной отказ агента всплывашкой отказа тела не притворяется — уходит наверх.

Цена ошибки: администратор видит на отказе переезда другие слова, чем видел, и не находит причину.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.transit import ServiceError, ServiceErrorHtml
from awgbot.agent.reserve import _moves
from awgbot.agent.reserve.move.model import NO_LINK, REFUSED, REFUSED_MARKED, STALE
from awgbot.bot import ui
from awgbot.bot.agent.refusal import tag
from awgbot.bot.screens import rsvmove
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import reserve as words
from awgbot.bot.texts.reserve import section as st_t
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

SAID = [
    ServiceError("пользователи уже не на этом сервере"),
    ServiceError("«Beta» не на связи"),
    ServiceError("гостевой экземпляр на «Beta» отвечает в Telegram — верни пользователей обычным путём"),
    ServiceError("Журнал событий с «Beta» принимается прямо сейчас — подожди"),
    ServiceError("x" * 400),
    ServiceErrorHtml("запись <code>vpn.example.org</code> не сменилась: HTTP 403"),
]


def _wire(e: ServiceError, op: str) -> ApiError:
    """Отказ, как он приходит через клиента: код и данные отказа агента, пометка операции."""
    sent = _moves.refused(e)
    return tag(ApiError(sent.name, dict(sent.data)), op)


@pytest.mark.parametrize("op", words.SAID_OPS)
@pytest.mark.parametrize("e", SAID, ids=lambda e: type(e).__name__ + ":" + str(e)[:12])
def test_the_toast_of_a_refusal_in_words_is_the_former_toast(op, e):
    got = _wire(e, op)
    assert got.data["why"] == (REFUSED_MARKED if e.html else REFUSED)
    assert rsvmove.refused(got) == ui.toast_cap(e, html=getattr(e, "html", False))


def test_the_marked_refusal_is_registered_as_markup_and_the_plain_one_is_not():
    for op in words.SAID_OPS:
        assert refusals.said("failed", {"why": REFUSED_MARKED, "said": "<b>x</b>"}, op).markup is True
        assert refusals.said("failed", {"why": REFUSED, "said": "<b>x</b>"}, op).markup is False


def test_the_rearm_and_the_guest_words_are_the_former_toasts():
    assert refusals.said("failed", {"why": STALE}, "reserve.rearm").text == st_t.REARM_STALE
    assert refusals.said("failed", {"why": NO_LINK}, "reserve.rearm").text == st_t.REARM_NO_LINK
    assert refusals.said("failed", {"why": NO_LINK}, "reserve.guest_back").text == \
        "Нет связи с ботом резерва — попробуй через минуту" == words.GUEST_NO_LINK


@pytest.mark.parametrize("e", [ApiError("denied", {"why": "role"}), ApiError("failed", {"why": STALE})],
                         ids=["denied", "stale"])
def test_another_refusal_is_not_shown_as_the_words_of_the_body(e):
    with pytest.raises(ApiError):
        rsvmove.refused(tag(e, "reserve.move"))

"""Слова отказов раздела «🛟 Резерв» (bot/texts/refusals/reserve.py) — те же, что говорили прежние
обработчики.

Действия раздела:
- кода нет — прежняя всплывашка «Кода нет — он появится после подключения резерва» (показ и письмо);
  резерва нет у смены кода — «Резерва нет»; приглашения нет и кнопка прежнего приглашения —
  «ℹ️ Приглашения больше нет»;
- отказ тела словами (`said`) — слова тела как есть, с заглавной во всплывашке и с «⚠️ » в переспросе;
  размеченные (`said_html`) — теги во всплывашке сняты, как у прежнего `toast_cap(…, html=True)`;
- письмо с кодом не ушло, файл настроек не пишется — их слова как есть;
- исполнитель действий раздела отдаёт отказ тела теми же словами, что прежний обработчик показывал из
  исключения.

Кнопки хода:
- отказ тела словами (`failed{why: refused}`): всплывашка — та же, что прежняя всплывашка с текстом
  отказа тела (заглавная первая буква, предел длины), и для размеченного отказа (разметка снята);
- возврат записи гостю: «кнопка устарела» и «нет связи с гостевым экземпляром» — прежние строки;
  просьба гостя о возврате без канала — прежняя строка;
- иной отказ агента всплывашкой отказа тела не притворяется — уходит наверх.

Цена ошибки: администратор видит другую причину на том же отказе или «внутреннюю ошибку» вместо слов
тела; на отказе переезда — другие слова, чем видел, и не находит причину.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.transit import ServiceError, ServiceErrorHtml
from awgbot.agent.reserve import _moves
from awgbot.agent.reserve.acts import model as acts
from awgbot.agent.reserve.acts.ops import said
from awgbot.agent.reserve.move.model import NO_LINK, REFUSED, REFUSED_MARKED, STALE
from awgbot.bot import ui
from awgbot.bot.agent.refusal import tag
from awgbot.bot.errors import error_toast, spoken
from awgbot.bot.screens import rsvmove
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import reserve as words
from awgbot.bot.texts.reserve import pairing as pt
from awgbot.bot.texts.reserve import section as st_t
from awgbot.proto.errors import ApiError
from awgbot.render.textfmt.atoms import toast_cap

pytestmark = pytest.mark.unit


# ── действия раздела ─────────────────────────────────────────────────────────
def _e(op: str, **data) -> ApiError:
    return tag(ApiError("failed", data), op)


@pytest.mark.parametrize("op, why, text", [
    ("reserve.code_show", acts.NO_CODE, "Кода нет — он появится после подключения резерва"),
    ("reserve.code_mail", acts.NO_CODE, "Кода нет — он появится после подключения резерва"),
    ("reserve.code_renew", "no_pair", "Резерва нет"),
    ("reserve.invite_cancel", acts.GONE, pt.CODE_GONE),
    ("reserve.invite_cancel", acts.FOREIGN, pt.CODE_GONE),
])
def test_codes_say_the_former_alerts(op, why, text):
    e = _e(op, why=why)
    assert spoken(e) and error_toast(e) == text


@pytest.mark.parametrize("op", ["reserve.code_renew", "reserve.dns_provider_next", "reserve.dns_token_put",
                                "reserve.invite", "reserve.invite_cancel", "reserve.accept_check", "reserve.accept_go",
                                "reserve.unpair"])
def test_the_words_of_a_body_go_as_the_former_exception(op):
    body = ServiceError("это не похоже на токен: одна строка без пробелов")
    e = tag(said(body), op)
    assert error_toast(e) == toast_cap(body) == ui.toast_cap(e)
    marked = ServiceErrorHtml("Не задан адрес сервера (<code>network.server_host</code>) — второму серверу некуда")
    e = tag(said(marked), op)
    assert e.data["why"] == acts.SAID_HTML
    assert error_toast(e) == toast_cap(marked, html=True), "теги во всплывашке не сняты"


@pytest.mark.parametrize("op, why", [("reserve.code_mail", acts.MAIL), ("reserve.ready_put", acts.UNWRITABLE),
                                     ("reserve.rf_mine_put", acts.UNWRITABLE), ("reserve.return_put", acts.UNWRITABLE)])
def test_mail_and_storage_refusals_go_with_their_words(op, why):
    e = _e(op, why=why, detail="smtp.example.org отказал")
    assert error_toast(e) == "Smtp.example.org отказал"


def test_a_refusal_the_section_does_not_know_is_not_spoken():
    assert not spoken(_e("reserve.code_show", why="other"))


# ── кнопки хода ──────────────────────────────────────────────────────────────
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

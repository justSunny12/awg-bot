"""Отправка доставки событий в Telegram (`bot/tg/send.py`): исход каждого ответа Bot API — своим классом.

Цена ошибки: сетевой сбой, принятый за отказ чату, — событие снято и не доставлено никогда; отказ чату, принятый
за сеть, — цикл доставки крутит одно и то же и шлёт письма о срочном; 429 без паузы — Telegram продлевает запрет;
«без изменений», принятое за отказ, — живое сообщение дублируется; токен или текст ответа в журнале — утечка.
"""
from __future__ import annotations

import json
import logging

import pytest
from aiogram import Bot
from aiogram.methods import EditMessageText, SendDocument, SendMessage
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.place import Place
from awgbot.bot.tg.pace import NET_HIGH_S, NET_LOW_S, Pace
from awgbot.bot.tg.send import PERSIST_TRIES, RETRY_AFTER_CAP, Sent, documents, edit, persist, send, settle
from tests5.kit.tg import (
    Reply,
    Tg,
    bad,
    conflict,
    forbidden,
    migrate,
    net,
    not_found,
    ok,
    raises,
    raw,
    retry,
    server_error,
    too_large,
    unauthorized,
)

TOKEN = "4242:" + "DUMMY" * 5
CHAT = 88
PLACE = Place(CHAT)
MARKUP = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="a", callback_data="b")]])


def _msg(mid: int = 7) -> dict:
    return {"message_id": mid, "date": 0, "chat": {"id": CHAT, "type": "private"}, "text": "x"}


class _Pace(Pace):
    """Темп с подставными часами: сон двигает часы и записывается; каждый `turn` — тоже."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []
        self.turns: list[int] = []
        super().__init__(clock=lambda: self.now, sleep=self._sleep)

    async def _sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    async def turn(self, chat: int) -> None:
        self.turns.append(chat)
        await super().turn(chat)


def _files(n: int) -> list[BufferedInputFile]:
    return [BufferedInputFile(b"DUMMY", filename=f"part{i}.tar") for i in range(n)]


async def test_a_message_goes_with_its_markup_and_returns_its_number():
    tg = Tg().on("sendMessage", ok(_msg(7)))
    pace = _Pace()
    sent = await send(Bot(TOKEN, session=tg), PLACE, "hello", MARKUP, silent=False, pace=pace)
    assert sent == Sent("ok", message=7) and sent.done
    m = tg.sent[0]
    assert isinstance(m, SendMessage) and (m.chat_id, m.text, m.reply_markup) == (CHAT, "hello", MARKUP)
    assert pace.turns == [CHAT]


@pytest.mark.parametrize("silent", [True, False])
async def test_silent_goes_to_disable_notification_as_given(silent):
    tg = Tg().on("sendMessage", ok(_msg())).on("sendDocument", ok(_msg()))
    bot = Bot(TOKEN, session=tg)
    await send(bot, PLACE, "x", None, silent=silent, pace=_Pace())
    await documents(bot, PLACE, _files(1), "cap", silent=silent, pace=_Pace())
    assert [m.disable_notification for m in tg.sent] == [silent, silent]


async def test_too_many_requests_within_the_cap_waits_and_retries_once_through_the_pace():
    tg = Tg().on("sendMessage", retry(3), ok(_msg(9)))
    pace = _Pace()
    sent = await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=pace)
    assert sent == Sent("ok", message=9)
    assert 3 in pace.slept and tg.names() == ["sendMessage"] * 2
    assert pace.turns == [CHAT, CHAT], "повтор тоже встаёт в темп"


async def test_too_many_requests_at_the_cap_still_waits_in_place():
    tg = Tg().on("sendMessage", retry(RETRY_AFTER_CAP), ok(_msg()))
    pace = _Pace()
    assert (await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=pace)).done
    assert RETRY_AFTER_CAP in pace.slept and RETRY_AFTER_CAP == 30


async def test_a_second_too_many_requests_is_later_without_a_third_try():
    tg = Tg().on("sendMessage", retry(2), retry(5), ok(_msg()))
    sent = await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=_Pace())
    assert sent == Sent("later", retry_after=5) and not sent.done
    assert tg.names() == ["sendMessage"] * 2


async def test_too_many_requests_over_the_cap_is_later_at_once_without_waiting():
    tg = Tg().on("sendMessage", retry(RETRY_AFTER_CAP + 1), ok(_msg()))
    pace = _Pace()
    sent = await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=pace)
    assert sent == Sent("later", retry_after=RETRY_AFTER_CAP + 1)
    assert RETRY_AFTER_CAP + 1 not in pace.slept and tg.names() == ["sendMessage"]


@pytest.mark.parametrize("reply", [net(connect=True), net(connect=False), server_error(), unauthorized(),
                                   not_found(), raw(502, "<html>502 Bad Gateway</html>"), raises(TimeoutError())],
                         ids=["connect", "timeout", "5xx", "401", "404", "not-json", "bare-timeout"])
async def test_telegram_out_of_reach_is_network(reply):
    tg = Tg().on("sendMessage", reply)
    assert await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=_Pace()) == Sent("network")


async def test_a_reply_aiogram_cannot_take_is_other_after_one_request():
    """Telegram ответил 200, сообщение уже в чате: повтор дал бы дубль."""
    tg = Tg().on("sendMessage", raw(200, json.dumps({"ok": True, "result": {"message_id": "x"}})))
    assert await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=_Pace()) == Sent("other")
    assert tg.names() == ["sendMessage"]


@pytest.mark.parametrize("reply", [migrate(-1001), conflict()], ids=["migrate", "conflict"])
async def test_migrate_and_conflict_are_other(reply):
    tg = Tg().on("sendMessage", reply)
    assert await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=_Pace()) == Sent("other")


@pytest.mark.parametrize(("reply", "blocked"), [
    (forbidden(), True), (forbidden("Forbidden: user is deactivated"), True), (bad("Bad Request: chat not found"), False),
    (forbidden("Forbidden: bot can't initiate conversation with a user"), False)],
    ids=["blocked", "deactivated", "no-chat", "never-started"])
async def test_a_refusal_of_the_chat_is_other_and_says_if_it_is_for_good(reply, blocked):
    tg = Tg().on("sendMessage", reply)
    assert await send(Bot(TOKEN, session=tg), PLACE, "x", None, silent=False, pace=_Pace()) == Sent("other", blocked=blocked)


async def test_unparsed_markup_is_markup():
    tg = Tg().on("sendMessage", bad("Bad Request: can't parse entities: Unsupported start tag \"q\" at byte 3"))
    assert await send(Bot(TOKEN, session=tg), PLACE, "<q>", None, silent=False, pace=_Pace()) == Sent("markup")


@pytest.mark.parametrize("fails", [1, PERSIST_TRIES - 1])
async def test_a_message_not_to_be_lost_is_repeated_while_telegram_is_out_of_reach(fails):
    tg = Tg().on("sendMessage", *[net(connect=False)] * fails, ok(_msg(9)))
    pace = _Pace()
    assert await persist(Bot(TOKEN, session=tg), PLACE, "x", MARKUP, pace=pace) == Sent("ok", message=9)
    assert [(m.text, m.reply_markup) for m in tg.sent] == [("x", MARKUP)] * (fails + 1)
    assert len([s for s in pace.slept if s >= NET_LOW_S]) == fails, "повтор без отступа"


async def test_a_message_not_to_be_lost_gives_up_after_its_tries():
    tg = Tg().on("sendMessage", net(connect=False))
    assert (await persist(Bot(TOKEN, session=tg), PLACE, "x", None, pace=_Pace())).outcome == "network"
    assert len(tg.sent) == PERSIST_TRIES


async def test_a_long_pause_of_telegram_is_waited_no_longer_than_the_backoff():
    tg = Tg().on("sendMessage", retry(3600), ok(_msg(9)))
    pace = _Pace()
    assert (await persist(Bot(TOKEN, session=tg), PLACE, "x", None, pace=pace)).done
    assert max(pace.slept) == NET_HIGH_S


async def test_a_refusal_of_the_chat_is_not_repeated():
    tg = Tg().on("sendMessage", forbidden())
    assert (await persist(Bot(TOKEN, session=tg), PLACE, "x", None, pace=_Pace())).outcome == "other"
    assert len(tg.sent) == 1


async def test_an_edit_carries_chat_message_text_and_markup():
    tg = Tg().on("editMessageText", ok(_msg(41)))
    sent = await edit(Bot(TOKEN, session=tg), CHAT, 41, "step 2", MARKUP, pace=_Pace())
    assert sent == Sent("ok", message=41)
    m = tg.sent[0]
    assert isinstance(m, EditMessageText)
    assert (m.chat_id, m.message_id, m.text, m.reply_markup) == (CHAT, 41, "step 2", MARKUP)


async def test_an_edit_without_changes_is_same_a_success_and_not_logged(caplog):
    caplog.set_level(logging.DEBUG, logger="awgbot.bot.tg")
    tg = Tg().on("editMessageText", bad("Bad Request: message is not modified: specified new message content "
                                        "and reply markup are exactly the same"))
    sent = await edit(Bot(TOKEN, session=tg), CHAT, 41, "x", None, pace=_Pace())
    assert sent == Sent("same") and sent.done
    assert not caplog.records


@pytest.mark.parametrize("text", ["Bad Request: message to edit not found", "Bad Request: message can't be edited",
                                  "Bad Request: MESSAGE_ID_INVALID"])
async def test_an_edit_of_a_missing_message_is_gone(text):
    tg = Tg().on("editMessageText", bad(text))
    assert await edit(Bot(TOKEN, session=tg), CHAT, 41, "x", None, pace=_Pace()) == Sent("gone")


@pytest.mark.parametrize("answer", [ok(_msg(41)), bad("Bad Request: message is not modified")])
async def test_the_outcome_of_an_action_stays_in_the_message_of_its_progress(answer):
    tg = Tg().on("editMessageText", answer)
    await settle(Bot(TOKEN, session=tg), PLACE, 41, "done", MARKUP, pace=_Pace())
    (m,) = tg.sent
    assert isinstance(m, EditMessageText) and (m.chat_id, m.message_id, m.text, m.reply_markup) == (CHAT, 41, "done", MARKUP)


@pytest.mark.parametrize("message", [None, 41])
async def test_the_outcome_with_no_message_to_edit_comes_as_a_new_one_and_is_repeated(message):
    """Хода нет или он не правится: действие исполнено, итог приходит новым сообщением и переживает сбой сети."""
    tg = Tg().on("editMessageText", bad("Bad Request: message to edit not found")).on(
        "sendMessage", net(connect=False), ok(_msg(9)))
    await settle(Bot(TOKEN, session=tg), PLACE, message, "done", MARKUP, pace=_Pace())
    new = [m for m in tg.sent if isinstance(m, SendMessage)]
    assert [(m.chat_id, m.text, m.reply_markup) for m in new] == [(CHAT, "done", MARKUP)] * 2
    assert len(tg.sent) == len(new) + (message is not None), "правка просится, только когда есть что править"


async def test_a_file_too_large_is_other_not_network():
    tg = Tg().on("sendDocument", too_large())
    assert await documents(Bot(TOKEN, session=tg), PLACE, _files(1), "", silent=False, pace=_Pace()) == Sent("other")


async def test_a_file_refused_by_description_is_other():
    tg = Tg().on("sendDocument", bad("Bad Request: file is too big"))
    assert await documents(Bot(TOKEN, session=tg), PLACE, _files(1), "", silent=False, pace=_Pace()) == Sent("other")


async def test_files_go_one_by_one_with_the_caption_and_one_delivered_is_ok():
    tg = Tg().on("sendDocument", too_large(), ok(_msg(12)))
    pace = _Pace()
    sent = await documents(Bot(TOKEN, session=tg), PLACE, _files(2), "caption", silent=True, pace=pace)
    assert sent == Sent("ok", message=12)
    assert [type(m) for m in tg.sent] == [SendDocument, SendDocument]
    assert [m.caption for m in tg.sent] == ["caption", "caption"] and pace.turns == [CHAT, CHAT]


async def test_no_file_delivered_gives_the_worst_refusal():
    tg = Tg().on("sendDocument", too_large(), net(connect=False))
    sent = await documents(Bot(TOKEN, session=tg), PLACE, _files(2), "", silent=False, pace=_Pace())
    assert sent == Sent("network"), "сеть сильнее отказа файлу: событие должно ждать"
    tg = Tg().on("sendDocument", net(connect=False), retry(RETRY_AFTER_CAP + 5))
    sent = await documents(Bot(TOKEN, session=tg), PLACE, _files(2), "", silent=False, pace=_Pace())
    assert sent == Sent("later", retry_after=RETRY_AFTER_CAP + 5)


async def test_a_pause_of_telegram_stops_the_files_when_none_delivered():
    tg = Tg().on("sendDocument", retry(RETRY_AFTER_CAP + 5), ok(_msg()))
    sent = await documents(Bot(TOKEN, session=tg), PLACE, _files(2), "", silent=False, pace=_Pace())
    assert sent == Sent("later", retry_after=RETRY_AFTER_CAP + 5)
    assert tg.names() == ["sendDocument"], "следующий файл попал бы под тот же запрет"


async def test_a_pause_of_telegram_after_a_delivered_file_stops_the_rest_and_is_ok():
    tg = Tg().on("sendDocument", ok(_msg(12)), retry(RETRY_AFTER_CAP + 5), ok(_msg(13)))
    sent = await documents(Bot(TOKEN, session=tg), PLACE, _files(3), "", silent=False, pace=_Pace())
    assert sent == Sent("ok", message=12)
    assert tg.names() == ["sendDocument"] * 2


async def test_an_empty_caption_is_not_sent():
    tg = Tg().on("sendDocument", ok(_msg()))
    await documents(Bot(TOKEN, session=tg), PLACE, _files(1), "", silent=False, pace=_Pace())
    assert tg.sent[0].caption is None


async def test_neither_the_token_nor_the_reply_text_reaches_the_log(caplog):
    caplog.set_level(logging.DEBUG)
    tg = (Tg().on("sendMessage", bad("Bad Request: chat not found DUMMY-REPLY"), net(connect=True), retry(99))
          .on("editMessageText", forbidden("Forbidden: DUMMY-REPLY")))
    bot = Bot(TOKEN, session=tg)
    for _ in range(3):
        await send(bot, PLACE, "DUMMY-TEXT", None, silent=False, pace=_Pace())
    await edit(bot, CHAT, 1, "DUMMY-TEXT", None, pace=_Pace())
    assert caplog.records
    assert "DUMMY-REPLY" not in caplog.text and "DUMMY-TEXT" not in caplog.text
    assert TOKEN not in caplog.text and "DUMMYDUMMY" not in caplog.text
    assert "No route to host" not in caplog.text


def _err(status: int, description: str, **parameters: int) -> Reply:
    body: dict = {"ok": False, "error_code": status, "description": description}
    if parameters:
        body["parameters"] = parameters
    return raw(status, json.dumps(body))


_ANSWER = {"message_id": 1, "date": 0, "chat": {"id": CHAT, "type": "private"}, "text": "DUMMY-REPLY"}
_LEAKS = [
    ("ok", (ok(_ANSWER),)),
    ("same", (_err(400, "Bad Request: message is not modified DUMMY-REPLY"),)),
    ("other", (_err(403, "Forbidden: DUMMY-REPLY"),)),
    ("markup", (_err(400, "Bad Request: can't parse entities DUMMY-REPLY"),)),
    ("gone", (_err(400, "Bad Request: message to edit not found DUMMY-REPLY"),)),
    ("network", (_err(500, "DUMMY-REPLY"),)),
    ("network", (_err(401, "DUMMY-REPLY"),)),
    ("network", (_err(404, "DUMMY-REPLY"),)),
    ("network", (raw(502, "<html>DUMMY-REPLY DUMMY-TEXT</html>"),)),
    ("network", (raises(TimeoutError("DUMMY-REPLY")),)),
    ("network", (net(connect=True),)),
    ("later", (_err(429, "Too Many Requests: DUMMY-REPLY", retry_after=99),)),
    ("ok", (_err(429, "Too Many Requests: DUMMY-REPLY", retry_after=1), ok(_ANSWER))),
    ("other", (_err(413, "DUMMY-REPLY"),)),
    ("other", (raw(200, json.dumps({"ok": True, "result": {"message_id": "DUMMY-TEXT"}})),)),
]


@pytest.mark.parametrize("outcome, replies", _LEAKS, ids=[f"{i}-{o}" for i, (o, _) in enumerate(_LEAKS)])
async def test_no_reply_puts_the_token_the_text_or_the_files_into_the_log(caplog, outcome, replies):
    caplog.set_level(logging.DEBUG)
    tg = Tg().on("editMessageText", *replies).on("sendDocument", *replies)
    bot = Bot(TOKEN, session=tg)
    sent = await edit(bot, CHAT, 1, "DUMMY-TEXT", None, pace=_Pace())
    assert sent.outcome == outcome
    files = [BufferedInputFile(b"DUMMY-BYTES", filename="DUMMY-NAME.tar") for _ in range(2)]
    await documents(bot, PLACE, files, "DUMMY-CAPTION", silent=False, pace=_Pace())
    for secret in ("DUMMY-REPLY", "DUMMY-TEXT", "DUMMY-CAPTION", "DUMMY-NAME", "DUMMY-BYTES", TOKEN, "DUMMYDUMMY",
                   "No route to host", "Too Many Requests", "Forbidden:", "Bad Request"):
        assert secret not in caplog.text


async def test_an_unknown_error_is_not_swallowed():
    """Незаданный ответ подставного Telegram — ошибка кода, а не исход отправки."""
    with pytest.raises(AssertionError):
        await send(Bot(TOKEN, session=Tg()), PLACE, "x", None, silent=False, pace=_Pace())

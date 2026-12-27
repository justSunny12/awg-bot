"""Отказ словами человеку (`bot/errors.py`) через вход и настоящий диспетчер: у нажатия — всплывашка, у сообщения —
строка «⚠️ …», слова — по виду отказа; сырой текст исключения, текст системы и путь файла хоста человеку не идут;
`denied` у нажатия — главная роли новым сообщением по новому ответу агента (и когда обработчик уже ответил на
нажатие); повтор доставки того же обновления под исполняющимся ключом — молча, прочая занятость агента — «агент не
отвечает».

Цена ошибки: человек видит трассу или путь файла хоста; упавшая кнопка крутит спиннер; после отзыва прав кнопка
отвечает словами прежней роли или, уже отвеченная, остаётся без главной; повтор под исполняющимся ключом пугает
отказом, а занятый агент молчит.
"""
from __future__ import annotations

import logging

import pytest
from aiogram.types import ErrorEvent

from awgbot.bot import errors
from awgbot.bot.place import Place
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.render import chat as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import admin, entry, sent_texts, stranger, who
from tests5.kit.tg import bad, ok

UID = 7
SECRET = "/etc/amnezia/secret.conf"
RAW = "KeyError: 'raw-trace-text'"


def agent(name: str, **data: object) -> RemoteError:
    return RemoteError(name, data, via="agent")


CASES = [
    (agent("denied", why="role"), words.DENIED),
    (agent("unavailable", op="x", why="absent"), words.AGENT_SILENT),
    (agent("unavailable", op="x", why="closing"), words.AGENT_SILENT),
    (agent("version", v="5.0.0", build="b" * 12), words.AGENT_SILENT),
    (agent("unavailable", via="core", code="failed", why="io", detail=RAW, path=SECRET), words.HOST_SILENT),
    (agent("unavailable", via="core", code="busy", detail=RAW), words.HOST_BUSY),
    (agent("unavailable", via="gw", code="timeout"), words.INTERNAL),
    (agent("unavailable", via="gateway", why="offline"), words.GATEWAY_SILENT),
    (agent("unavailable", via="gateway", why="line"), words.GATEWAY_LINE),
    (agent("unavailable", via="gateway", why="denied"), words.GATEWAY_DENIED),
    (agent("unavailable", via="gateway", why="closed"), words.TIMED_OUT),
    (agent("unavailable", via="gateway", why="timeout"), words.TIMED_OUT),
    (agent("stale"), words.STALE),
    (agent("busy", retry=True, why="executor"), words.AGENT_SILENT),
    (agent("busy", retry=True, why="in_flight"), words.AGENT_SILENT),
    (agent("busy", retry=True, why="read_scope"), words.AGENT_SILENT),
    (agent("busy", retry=True), words.AGENT_SILENT),
    (agent("timeout"), words.TIMED_OUT),
    (agent("failed", why="interrupted"), words.INTERRUPTED),
    (agent("failed", why="shown_once"), words.SHOWN_ONCE),
    (agent("failed", why="unwritable", file="agent/network.yaml", line=3), words.UNWRITABLE),
    (agent("failed", why="read", path=SECRET), words.INTERNAL),
    (agent("busy", why="locked"), words.INTERNAL),
    (agent("internal"), words.INTERNAL),
    (agent("invalid", path="$.name", why="max"), words.INTERNAL),
    (ApiError("failed", {"why": "token"}), words.INTERNAL),
    (KeyError("raw-trace-text"), words.INTERNAL),
]
IDS = ["denied", "agent-absent", "agent-closing", "version", "host", "host-busy", "other-hop",
       "gateway-offline", "gateway-line", "gateway-denied", "gateway-closed", "gateway-timeout", "stale",
       "busy-executor", "busy-in-flight", "busy-read-scope", "busy-no-why", "timeout", "interrupted",
       "shown-once", "unwritable", "failed-path", "busy", "internal", "invalid", "own-api-error", "exception"]


def _raising(e: BaseException):
    async def act(data):
        raise e
    return act


@pytest.mark.parametrize("e, word", CASES, ids=IDS)
async def test_a_message_gets_a_line_with_the_words_of_the_refusal(sockdir, e, word):
    async with entry(sockdir) as s:
        s.act = _raising(e)
        await s.feed(s.says(UID, "x"))
        assert sent_texts(s.tg) == [fail(word)]


@pytest.mark.parametrize("e, word", [c for c in CASES if c[1] != words.DENIED],
                         ids=[i for i, c in zip(IDS, CASES) if c[1] != words.DENIED])
async def test_a_press_gets_an_alert_with_the_words_of_the_refusal(sockdir, e, word):
    async with entry(sockdir) as s:
        s.act = _raising(e)
        await s.feed(s.presses(UID))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == \
            [("answerCallbackQuery", toast_cap(word), True)]


async def test_no_raw_text_detail_or_path_reaches_the_person_and_the_trace_goes_to_the_log(sockdir, caplog):
    async with entry(sockdir) as s:
        for e in (KeyError("raw-trace-text"), agent("unavailable", via="core", code="failed", detail=RAW, path=SECRET),
                  agent("failed", why="write", path=SECRET)):
            s.act = _raising(e)
            with caplog.at_level(logging.INFO, logger="awgbot.bot.errors"):
                await s.feed(s.says(UID, "x"))
                await s.feed(s.presses(UID))
        said = " ".join(sent_texts(s.tg))
        assert "raw-trace-text" not in said and SECRET not in said
        assert any(r.exc_info for r in caplog.records), "трасса исключения не в журнале"
        assert any(SECRET in r.getMessage() for r in caplog.records), "данные отказа не в журнале"


async def test_a_repeated_press_under_a_running_key_is_answered_silently(sockdir):
    async with entry(sockdir) as s:
        s.act = _raising(agent("busy", retry=True, why="running"))
        await s.feed(s.presses(UID))
        await s.feed(s.says(UID, "x"))
        assert [(m.__api_method__, m.text) for m in s.tg.sent] == [("answerCallbackQuery", None)]


async def test_a_denied_press_shows_the_main_of_the_new_role_once(sockdir):
    async with entry(sockdir) as s:
        s.access.answer("whoami", who(UID, "user"))
        s.act = _raising(agent("denied", why="role"))
        await s.feed(s.presses(UID, mid=555))
        assert s.whoami_calls() == 2, "кэш не сброшен"
        assert len(s.main) == 1 and s.main[0][0] == Place(UID) and s.main[0][1]["role"] == "client"
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery", "editMessageReplyMarkup"]
        assert s.tg.sent[0].text == words.STALE_MENU and s.tg.sent[1].reply_markup is None


async def test_a_denied_press_already_answered_by_the_handler_still_dims_and_shows_the_main(sockdir):
    async with entry(sockdir) as s:
        s.tg.reset("answerCallbackQuery").on("answerCallbackQuery", ok(True), bad("query is too old"))
        s.access.answer("whoami", who(UID, "user"))

        async def act(data):
            await data["event_update"].callback_query.answer()
            raise agent("denied", why="role")

        s.act = act
        await s.feed(s.presses(UID, mid=555))
        # ответ на нажатие — один: главная после смены прав второго не шлёт
        assert s.tg.names() == ["answerCallbackQuery", "editMessageReplyMarkup"]
        assert len(s.main) == 1 and s.main[0][0] == Place(UID) and s.main[0][1]["role"] == "client"


async def test_a_denied_press_of_someone_who_became_a_stranger_is_only_told_no(sockdir):
    async with entry(sockdir, admin()) as s:
        s.access.answer("whoami", stranger())
        s.act = _raising(agent("denied", why="role"))
        await s.feed(s.presses(UID))
        assert s.main == []
        assert [(m.__api_method__, m.text) for m in s.tg.sent] == [("answerCallbackQuery", toast_cap(words.DENIED))]


async def test_a_reply_that_cannot_be_sent_does_not_raise(sockdir):
    async with entry(sockdir) as s:
        s.tg.reset("sendMessage").on("sendMessage", lambda tg, bot, m: _boom())
        s.act = _raising(KeyError("x"))
        await s.feed(s.says(UID, "x"))
        assert s.tg.names() == ["sendMessage"]


async def _boom():
    raise RuntimeError("chat is gone")


async def test_the_dispatcher_fallback_answers_without_calling_the_agent(sockdir):
    async with entry(sockdir) as s:
        press = s.presses(UID)
        assert await errors.on_error(ErrorEvent(update=press, exception=ValueError(RAW))) is True
        message = s.says(UID, "x")
        await errors.on_error(ErrorEvent(update=message, exception=agent("timeout")))
        assert sent_texts(s.tg) == [toast_cap(words.INTERNAL), fail(words.TIMED_OUT)]
        assert s.agent.actors == []


def test_a_secret_already_shown_is_its_own_kind_and_not_internal():
    """Повтор доставки нажатия с выпущенным кодом — не сбой: свой вид, без трассы как у внутренней ошибки."""
    assert errors.kind_of(agent("failed", why="shown_once")) == "shown"
    assert errors.kind_of(agent("failed", why="code_unknown")) == "internal"


def test_a_secret_already_shown_goes_to_the_log_as_info_not_as_a_failure(caplog):
    with caplog.at_level(logging.INFO, logger="awgbot.bot.errors"):
        errors.note(agent("failed", why="shown_once"), "shown")
        errors.note(agent("failed", why="write"), "internal")
    assert [r.levelno for r in caplog.records] == [logging.INFO, logging.WARNING]


def test_a_refusal_of_another_link_is_internal():
    assert errors.kind_of(RemoteError("denied", {}, via="core")) == "internal"
    assert errors.kind_of(agent("busy", retry=True, why="running")) == "repeat"
    for why in ("executor", "in_flight", "read_scope"):
        assert errors.kind_of(agent("busy", retry=True, why=why)) == "agent", why
    assert errors.kind_of(agent("busy", retry=True)) == "agent", "busy без причины проглочен молча"


# ── нажатие без доступного сообщения ────────────────────────────────────

async def test_a_press_without_a_message_is_answered_as_stale_and_the_main_goes_to_the_persons_chat(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.presses(UID, form="inline"))
        assert s.got == [], "нажатие без сообщения дошло до обработчика раздела"
        assert s.tg.names() == ["answerCallbackQuery"], "гасить нечего — а гашение ушло"
        assert s.tg.sent[0].text == words.STALE_MENU
        assert len(s.main) == 1 and s.main[0][0] == Place(UID) and s.main[0][1]["role"] == "admin"


async def test_a_denied_main_of_a_press_without_a_message_shows_the_main_of_the_new_role(sockdir):
    async with entry(sockdir) as s:
        s.access.answer("whoami", who(UID, "user"))
        shown: list[tuple[Place, dict]] = []

        async def main_once(bot, place, **ctx):
            shown.append((place, ctx))
            if len(shown) == 1:
                raise agent("denied", why="role")

        s.gate._main = main_once
        await s.feed(s.presses(UID, form="inline"))
        assert s.whoami_calls() == 2, "кэш не сброшен"
        assert len(shown) == 2 and shown[1][0] == Place(UID) and shown[1][1]["role"] == "client"
        assert s.tg.names() == ["answerCallbackQuery", "answerCallbackQuery"], "человек остался без ответа"
        assert s.got == []


async def test_a_press_under_an_inaccessible_message_only_stops_the_spinner(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.presses(UID, mid=555, form="gone"))
        assert s.got == [], "нажатие под недоступным сообщением дошло до обработчика раздела"
        assert s.tg.names() == ["answerCallbackQuery"], "ушло что-то кроме пустого ответа"
        assert s.tg.sent[0].text is None and not s.tg.sent[0].show_alert
        assert s.main == [], "главная поверх меню, которое уже есть"


async def test_a_refused_answer_under_an_inaccessible_message_is_silent(sockdir):
    async with entry(sockdir) as s:
        s.tg.reset("answerCallbackQuery").on("answerCallbackQuery", bad("Bad Request: query is too old"))
        await s.feed(s.presses(UID, mid=555, form="gone"))
        assert s.tg.names() == ["answerCallbackQuery"], "отказ ответа разобран как отказ агента"
        assert s.got == [] and s.main == []


async def test_a_stranger_pressing_under_an_inaccessible_message_hears_nothing(sockdir):
    async with entry(sockdir, stranger()) as s:
        await s.feed(s.presses(UID, mid=555, form="gone"))
        assert s.got == [] and s.main == [] and s.tg.sent == []


async def test_a_stranger_pressing_without_a_message_hears_nothing(sockdir):
    async with entry(sockdir, stranger()) as s:
        await s.feed(s.presses(UID, form="inline"))
        assert s.got == [] and s.main == [] and s.tg.sent == []


async def test_an_ordinary_press_still_reaches_the_handler(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.presses(UID, mid=555))
        assert len(s.got) == 1 and s.got[0]["role"] == "admin" and s.main == []


# ── предметный отказ словами раздела ────────────────────────────────────────

WORDS = {"active": "already", "kind": "unknown"}


def test_why_is_the_code_of_a_subject_refusal_only():
    assert errors.why(RemoteError("failed", {"why": "active"})) == "active"
    assert errors.why(RemoteError("failed", {})) is None
    assert errors.why(RemoteError("denied", {"why": "owner"})) is None
    assert errors.why(ValueError("x")) is None


async def test_a_refusal_with_a_code_of_the_table_is_words_and_others_go_to_the_entry(sockdir):
    async with entry(sockdir) as s:
        cb = s.presses(UID, "x", mid=500).callback_query
        msg = s.says(UID, "x").message
        assert await errors.refused(msg, RemoteError("failed", {"why": "kind"}), WORDS) == fail(WORDS["kind"])
        assert await errors.refused(cb, RemoteError("failed", {"why": "active"}), WORDS) == WORDS["active"]
        answer = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"][-1]
        assert answer.show_alert is True and answer.text == toast_cap(WORDS["active"])
        for e in (RemoteError("failed", {"why": "other"}), RemoteError("denied", {}), RemoteError("busy", {})):
            with pytest.raises(RemoteError) as got:
                await errors.refused(cb, e, WORDS)
            assert got.value is e

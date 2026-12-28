"""Код с экрана шлюза сообщением, без нажатий: по какой форме текст узнаётся кодом, чьей заявке он уходит и чем кончается.

Цена ошибки: администратор прислал код, а бот промолчал или назвал кодом имя устройства, которое ждал открытый ввод; чужая
заявка теряет попытку; код, присланный дважды, тратит две из трёх; код остаётся в истории чата; обычный текст исчезает из
чата; оборванная связь выглядит как «не вышло», и человек повторяет уже исполненное.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import threading

import pytest
from aiogram import Router

from awgbot.agent.slots.model import JoinVerdict
from awgbot.bot import routers
from awgbot.bot.callbacks import GwJoinCB
from awgbot.bot.gateways import joining
from awgbot.bot.handlers.admin.gateways import joincode
from awgbot.bot.place import Place
from awgbot.bot.states import AdminSelfAddDevice
from awgbot.bot.store import content, nav
from awgbot.bot.store import live as records
from awgbot.proto.errors import RemoteError
from awgbot.render import chat
from awgbot.render.gateways import joining as words
from tests5.bot._agent import LIMIT_S, until
from tests5.bot._entry import who
from tests5.bot.gateways._joins import (  # noqa: F401 — фикстура held
    CMD,
    JID,
    NAME,
    NOTE_MID,
    OLD,
    SERVED,
    deliver,
    held,
    join_of,
    on,
    typed,
    wire,
)
from tests5.bot.gateways._stand import AT, UID, stand
from tests5.bot.profiles._card import datas

CODE = "K7F-2QX"
SENT = {"slot": 2, "join": JID, "code": "K7F2QX"}
CANCEL = GwJoinCB(action="cancel", slot=2, jid=JID).pack()
LATER, LATER_MID = "00000000000000b3", 930                  # вторая заявка того же чата — слот 3


def _verdict(result: str, left: int = 2, join=None) -> JoinVerdict:
    return JoinVerdict(result=result, left=left, join=join, revert=None)  # type: ignore[arg-type]


def _bound(h, chat_id: int = UID, mid: int = NOTE_MID, *, slot: int = 2, jid: str = JID) -> None:
    records.bind(h.s.db, joining.key(slot, jid), chat_id, mid, AT)


def _came(h, held, kind: str = "new") -> None:
    """Шлюз подключился, сообщение подключения стоит в чате; код агенту — «не совпал», пока тест не сказал иного."""
    wire(h, held)
    held["join"] = join_of("connected", kind, hosts=1)
    _bound(h)
    h.modules["slots"].answer("join_code", _verdict("wrong", join=held["join"]))


def _codes(h) -> list[dict]:
    return h.modules["slots"].calls_of("join_code")


def _deleted(h, mid: int) -> bool:
    return any(m.__api_method__ == "deleteMessage" and m.message_id == mid for m in h.s.tg.sent)


def _ctx(h):
    return h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID)


async def _naming(h) -> list[str]:
    """Открыт ввод имени устройства; ответ — что в него пришло. Разбор — на месте разделов: после кода, раньше меню."""
    got: list[str] = []
    router = Router(name="probe.name")

    @router.message(AdminSelfAddDevice.name)
    async def on_name(message) -> None:
        got.append(message.text)
    h.dp.include_router(router)
    at = [r.name for r in h.dp.sub_routers].index("home")
    h.dp.sub_routers.insert(at, h.dp.sub_routers.pop())
    await _ctx(h).set_state(AdminSelfAddDevice.name)
    return got


# ── форма ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, code", [
    (CODE, "K7F2QX"), (" k7f2qx ", "k7f2qx"), ("K7F 2QX", "K7F2QX"), ("k 7 f - 2 q x", "k7f2qx"), ("K7F", "K7F"),
    ("A" * joincode.CODE_MAX, "A" * joincode.CODE_MAX),
], ids=["shown", "plain", "spaced", "loose", "short", "longest"])
async def test_a_short_word_without_a_dialog_is_the_code(sockdir, held, text, code):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        mid = await typed(h, text)
        assert _codes(h) == [{**SENT, "code": code}] and _deleted(h, mid)


@pytest.mark.parametrize("text", ["как дела", "и так далее", "ping K7F-2QX", "/K7F2QX", "t.me/abc", "a@b.co", "10.8.1.2:80",
                                  "A" * (joincode.CODE_MAX + 1), "---"])
async def test_any_other_text_goes_on_and_costs_the_agent_nothing(sockdir, held, text):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        mid = await typed(h, text)
        assert h.modules["slots"].calls_of("join") == [] and _codes(h) == [] and not _deleted(h, mid)


async def test_a_link_that_telegram_marked_is_not_a_code(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        upd = h.s.says(UID, "abc.com", extra={"entities": [{"type": "url", "offset": 0, "length": 7}]})
        await h.dp.feed_update(h.s.bot, upd)
        assert h.modules["slots"].calls_of("join") == [] and not _deleted(h, upd.message.message_id)


async def test_the_code_passes_an_open_input_and_leaves_it_alive(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        names = await _naming(h)
        for text in ("iPhone", "K7F2QX", "K7F 2QX", "Mac"):
            mid = await typed(h, text)
            assert not _deleted(h, mid)
        assert names == ["iPhone", "K7F2QX", "K7F 2QX", "Mac"] and h.modules["slots"].calls_of("join") == []
        mid = await typed(h, "M03-556")
        assert _codes(h) == [{**SENT, "code": "M03556"}] and _deleted(h, mid) and len(names) == 4
        assert await _ctx(h).get_state() == AdminSelfAddDevice.name.state
        await typed(h, "iPhone 2")
        assert names[-1] == "iPhone 2"


# ── чья заявка ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("join", [None, join_of("waiting"), join_of("accepted", hosts=1), join_of("connected", hosts=1, jid=OLD)],
                         ids=["none", "waiting", "accepted", "another"])
async def test_without_a_join_waiting_for_the_code_the_text_goes_on(sockdir, held, join):
    """Имя — в открытый ввод; приглашение, чей диалог пропал, — в ответ о закрытом вводе."""
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        held["join"] = join
        nav.touch(h.s.db, Place(UID), 4100)
        content.add(h.s.db, Place(UID), 4100)
        await typed(h, "K7F2QX")
        assert chat.INPUT_LOST in h.shown
        names = await _naming(h)
        await typed(h, CODE)
        assert names == [CODE] and _codes(h) == []


async def test_a_join_shown_in_another_chat_is_not_asked_about(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        records.unbind(h.s.db, joining.key(2, JID), UID)
        _bound(h, 8, 950)
        mid = await typed(h, CODE)
        assert h.modules["slots"].calls_of("join") == [] and not _deleted(h, mid)


async def test_the_second_admin_sends_the_code_from_his_chat(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        _bound(h, 8, 950)
        mid = await typed(h, CODE, 8)
        assert _codes(h) == [SENT] and _deleted(h, mid)
        assert ("slots.join_code", "telegram:8") in h.s.agent.actors
        assert words.prompt()[0] in on(h, 950)[-1] and on(h) == []


async def test_only_an_admin_sends_the_code(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.s.access.reset("whoami").answer("whoami", who(UID, "user"))
        mid = await typed(h, CODE)
        assert h.modules["slots"].calls_of("join") == [] and _codes(h) == [] and not _deleted(h, mid)


async def test_the_code_is_taken_after_a_restart_of_the_bot(sockdir, held):
    """Диалоги и ожидания живут в памяти процесса: заявку помнят агент и запись сообщения."""
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        await deliver(h, "connected")
        assert words.prompt()[0] in on(h)[-1]
        h.dp = routers.make_dispatcher("server", link=h.s.link, port=h.s.port, db=h.s.db)
        await typed(h, CODE)
        assert _codes(h) == [SENT] and words.wrong(2) in on(h)[-1]


def _two(h, held) -> None:
    """Две заявки чата ждут код: слот 2 выпущен первым, слот 3 — вторым."""
    _came(h, held)
    joins = {2: held["join"], 3: dataclasses.replace(held["join"], slot=3, id=LATER)}
    h.modules["slots"].reset("join").answer_with("join", lambda slot: joins[slot])
    _bound(h, mid=LATER_MID, slot=3, jid=LATER)


async def test_of_two_joins_the_code_is_for_the_gateway_that_came_last(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _two(h, held)
        await deliver(h, "connected", slot=3, jid=LATER)
        await deliver(h, "connected")                       # выпущен раньше, а подключился позже
        await typed(h, CODE)
        assert _codes(h) == [SENT]
        await deliver(h, "wrong_code", slot=3, jid=LATER, left=2)
        await typed(h, CODE)
        assert _codes(h)[1:] == [SENT], "ответ на код — не подключение"
        await deliver(h, "reconnected", slot=3, jid=LATER)
        await typed(h, CODE)
        assert _codes(h)[2:] == [{**SENT, "slot": 3, "join": LATER}]


async def test_of_two_joins_a_reply_names_its_own(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _two(h, held)
        await typed(h, CODE, to=NOTE_MID)
        await typed(h, CODE, to=LATER_MID)
        await typed(h, CODE, to=4100)                       # ответ не на сообщение подключения — как без ответа
        assert [c["slot"] for c in _codes(h)] == [2, 3, 3]


async def test_a_reply_to_a_join_that_waits_for_no_code_does_not_spend_the_tries_of_another(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _two(h, held)
        joins = {2: join_of("waiting"), 3: dataclasses.replace(held["join"], slot=3, id=LATER)}
        h.modules["slots"].reset("join").answer_with("join", lambda slot: joins[slot])
        await typed(h, CODE, to=NOTE_MID)
        assert _codes(h) == []
        await typed(h, CODE)
        assert [c["slot"] for c in _codes(h)] == [3]


# ── исход ────────────────────────────────────────────────────────────────────

async def test_a_wrong_code_says_why_over_the_prompt_and_the_step_draws_the_same(sockdir, held, caplog):
    caplog.set_level(logging.DEBUG)
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        await typed(h, CODE)
        shown = on(h)[-1]
        assert words.wrong(2) in shown and shown.index(words.wrong(2)) < shown.index(words.prompt()[0])
        assert datas(shown) == [CANCEL] and CMD not in shown
        await deliver(h, "wrong_code", left=2)
        assert on(h)[-1] == shown
        h.modules["slots"].reset("join_code").answer("join_code", _verdict("ok", join=join_of("accepted")))
        await typed(h, "k7f2qx")
        assert on(h)[-1] == words.accepted(NAME, 2)
        assert not {"K7F-2QX", "K7F2QX", "k7f2qx"} & set(caplog.text.replace("'", " ").split()), "код — не в журнал"
        assert await _ctx(h).get_data() == {} and await _ctx(h).get_state() is None


@pytest.mark.parametrize("result, said", [("format", words.FORMAT), ("wait", words.EARLY)])
async def test_an_answer_that_spends_no_try_keeps_the_prompt(sockdir, held, result, said):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.modules["slots"].reset("join_code").answer("join_code", _verdict(result, 3, held["join"]))
        await typed(h, "K7F")
        assert words.warned(said) in on(h)[-1] and words.prompt()[0] in on(h)[-1] and datas(on(h)[-1]) == [CANCEL]


@pytest.mark.parametrize("kind, result, want", [
    ("new", "refused", words.refused(NAME, 0)),
    ("replace", "refused", words.refused(NAME, 2)),
    ("new", "expired", words.expired(NAME, 0)),
    ("new", "gone", words.warned(words.GONE)),
])
async def test_the_end_of_tries_the_deadline_and_a_closed_join_are_the_last_word(sockdir, held, kind, result, want):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held, kind)
        h.modules["slots"].reset("join_code").answer("join_code", _verdict(result, 0, join_of("closing", kind)))
        await typed(h, CODE)
        assert on(h)[-1] == want


@pytest.mark.parametrize("refusal, said", [
    (RemoteError("failed", {"why": "device", "device": "foreign"}, via="agent"), words.DEVICE["foreign"]),
    (RemoteError("failed", {"why": "address_busy"}, via="agent"), words.ADDRESS_BUSY),
    (RemoteError("busy", {"why": "restart"}, via="agent"), words.RESTART),
    (RemoteError("unavailable", {"via": "core", "code": "failed"}, via="agent"), chat.HOST_SILENT),
], ids=["device", "address", "restart", "host"])
async def test_a_refusal_after_the_code_is_said_over_the_prompt(sockdir, held, refusal, said):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.modules["slots"].reset("join_code").refuse("join_code", refusal.name, dict(refusal.data))
        await typed(h, CODE)
        assert said in on(h)[-1] and words.prompt()[0] in on(h)[-1]


async def test_an_unknown_outcome_is_said_and_the_prompt_stays(sockdir, held):
    """Агент не ответил в срок: заявка открыта, и отменить её больше негде — приглашение и кнопка остаются."""
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.modules["slots"].reset("join_code").refuse("join_code", "timeout", {})
        await typed(h, CODE)
        assert chat.TIMED_OUT in on(h)[-1] and words.prompt()[0] in on(h)[-1] and datas(on(h)[-1]) == [CANCEL]


async def test_a_join_not_read_spends_no_try_and_the_admin_is_told(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.modules["slots"].reset("join").refuse("join", "timeout", {})
        sent = len(h.s.tg.sent)
        mid = await typed(h, CODE)
        assert _codes(h) == [] and on(h) == [] and _deleted(h, mid)
        assert [m for m in h.s.tg.sent[sent:] if m.__api_method__ != "deleteMessage"], "человек остался без ответа"


# ── двойная отправка ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("late", [False, True], ids=["at-once", "read-after-the-answer"])
async def test_a_second_message_while_the_first_waits_spends_no_try(sockdir, held, late):
    """`late` — второе пришло при занятой заявке, а прочитало её уже после ответа первому."""
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        slots, answer, read = h.modules["slots"], threading.Event(), threading.Event()
        reads: list[int] = []

        def join(slot):
            reads.append(slot)
            if late and len(reads) == 2:
                assert read.wait(LIMIT_S)
            return held["join"]

        def code(slot, join, code):
            assert answer.wait(LIMIT_S)
            return _verdict("wrong", join=held["join"])
        slots.reset("join").answer_with("join", join)
        slots.reset("join_code").answer_with("join_code", code)
        first = asyncio.create_task(typed(h, CODE))
        await until(lambda: len(_codes(h)) == 1)
        second = asyncio.create_task(typed(h, CODE))
        await until(lambda: len(reads) == 2)
        if not late:
            assert _deleted(h, await asyncio.wait_for(second, LIMIT_S))
        answer.set()
        await first
        read.set()
        assert _deleted(h, await second) and len(_codes(h)) == 1
        await typed(h, CODE)
        assert len(_codes(h)) == 2, "заявка отпущена — следующий код уходит агенту"


async def test_a_failed_send_lets_the_join_go(sockdir, held):
    async with stand(sockdir, served=SERVED) as h:
        _came(h, held)
        h.modules["slots"].reset("join_code").refuse("join_code", "invalid", {"why": "code"}).answer(
            "join_code", _verdict("ok", join=join_of("accepted")))
        await typed(h, CODE)
        await typed(h, CODE)
        assert len(_codes(h)) == 2 and on(h)[-1] == words.accepted(NAME, 2)

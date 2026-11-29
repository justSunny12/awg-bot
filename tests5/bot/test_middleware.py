"""Вход бота (`bot/middleware.py`) через настоящий диспетчер, настоящее соединение и подставного агента: слово роли
по ответу агента, незнакомцу — только команды активации, группы и обновления без пользователя — молча, актор и
ключ обновления, кэш `whoami` и его сброс, отметка «написал» с номером своего бота, «агент не отвечает»,
часы показа.

Цена ошибки: незнакомец получает ответ (бот выдаёт себя) или экраны; права, отозванные агентом, живут в кэше;
два действия одного обновления под одним ключом; отметка «написал» с чужим номером бота — агент считает диалог
закрытым; при лежащем агенте каждое сообщение — та же строка.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.identity import api as identity_api
from awgbot.bot import middleware
from awgbot.bot.store import meta, nav
from awgbot.proto.errors import RemoteError
from awgbot.render import chat as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, WHEN, admin, entry, stranger, who

UID = 7


# ── слово роли ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("whom, word", [
    (admin(), "admin"),
    (who(UID, "user"), "client"),
    (who(UID, "user", "holder"), "client"),
    (who(UID, "holder", state="invited"), "invited"),
], ids=["admin", "user", "user-holder", "holder"])
async def test_the_route_word_comes_from_the_agent_answer(sockdir, whom, word):
    async with entry(sockdir, whom) as s:
        await s.feed(s.says(UID, "привет"))
        assert [d["role"] for d in s.got] == [word]
        assert s.got[0]["who"] == whom and s.got[0]["actor"] == f"telegram:{UID}"


@pytest.mark.parametrize("text", ["/start", "/code ABCDEFGH12", "/start@alpha_bot ABCDEFGH12", "  /start  "])
async def test_a_stranger_passes_only_with_the_activation_commands(sockdir, text):
    async with entry(sockdir, stranger()) as s:
        await s.feed(s.says(UID, text))
        assert [d["role"] for d in s.got] == ["activation"]


@pytest.mark.parametrize("whom", [stranger(), who(UID, "user", state="none")], ids=["no-roles", "user-not-active"])
async def test_a_stranger_gets_silence_for_text_presses_and_messages_without_text(sockdir, whom):
    async with entry(sockdir, whom) as s:
        await s.feed(s.says(UID, "просто текст"))
        await s.feed(s.says(UID, "/help"))
        await s.feed(s.presses(UID, "menu:main"))
        await s.feed(s.says(UID, None, extra={"location": {"latitude": 1.0, "longitude": 2.0}}))
        assert s.got == [] and s.tg.sent == [], "незнакомец получил ответ"


async def test_groups_channels_and_updates_without_a_user_are_silent_and_cost_no_call(sockdir):
    async with entry(sockdir) as s:
        for kind in ("group", "supergroup", "channel"):
            await s.feed(s.says(UID, "/start", chat={"id": -100, "type": kind}))
        await s.feed(s.says(UID, "/start", anonymous=True))
        assert s.got == [] and s.tg.sent == [] and s.whoami_calls() == 0
        await s.feed(s.says(UID, "/start"))
        assert len(s.got) == 1


# ── актор и ключ ─────────────────────────────────────────────────────────────

async def test_the_actor_and_the_update_key_reach_the_agent(sockdir):
    async with entry(sockdir) as s:
        identity = s.link.of(identity_api.Api, "identity")

        async def act(data):
            await identity.label_refresh("telegram", str(UID), "Ann", "ann")
            await identity.label_refresh("telegram", str(UID), "Bob", "bob")

        s.act = act
        message = s.says(UID, "x")
        await s.feed(message)
        press = s.presses(UID, "x", mid=555)
        await s.feed(press)
        mid = message.message.message_id
        cb = press.callback_query.id
        assert s.agent.keys == [f"telegram:{UID}|msg:{BOT_ID}:{UID}:{mid}:1", f"telegram:{UID}|msg:{BOT_ID}:{UID}:{mid}:2",
                                f"telegram:{UID}|cb:{cb}:1", f"telegram:{UID}|cb:{cb}:2"]
        assert {a for _, a in s.agent.actors} == {f"telegram:{UID}"}


async def test_the_message_key_takes_the_bot_number_from_the_token_when_getme_did_not_pass(sockdir):
    async with entry(sockdir, named=None, token_id=9999) as s:
        await s.feed(s.says(UID, "x"))
        assert s.identity.calls_of("seen")[0]["adapter"] == "telegram:9999"


# ── кэш `whoami` ─────────────────────────────────────────────────────────────

async def test_the_second_update_of_an_actor_costs_no_second_whoami(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        await s.feed(s.presses(UID))
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 1 and len(s.got) == 3


async def test_a_denied_call_makes_the_next_update_ask_again(sockdir):
    async with entry(sockdir) as s:
        async def act(data):
            raise RemoteError("denied", {"why": "role"}, via="agent")

        s.act = act
        await s.feed(s.says(UID, "a"))
        s.act = None
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 2


async def test_forget_drops_one_actor_or_all(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(8, "a"))
        assert s.whoami_calls() == 2
        s.gate.forget(f"telegram:{UID}")
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(8, "a"))
        assert s.whoami_calls() == 3
        s.gate.forget(None)
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(8, "a"))
        assert s.whoami_calls() == 5


# ── «написал» ────────────────────────────────────────────────────────────────

async def test_seen_on_every_update_with_the_own_bot_number_and_no_key(sockdir):
    async with entry(sockdir, who(UID, "user"), token_id=1111) as s:
        await s.feed(s.says(UID, "a"))
        await s.feed(s.presses(UID))
        calls = s.identity.calls_of("seen")
        assert len(calls) == 2
        assert calls[0] == {"provider": "telegram", "subject": str(UID), "label": "Ann", "handle": "ann",
                            "adapter": f"telegram:{BOT_ID}"}
        assert s.agent.keys == [], "отметка «написал» ушла под ключом"


async def test_no_seen_for_a_stranger_without_a_participant(sockdir):
    async with entry(sockdir, stranger()) as s:
        await s.feed(s.says(UID, "/start"))
        assert s.identity.calls_of("seen") == [] and len(s.got) == 1


async def test_a_refused_seen_does_not_stop_the_update(sockdir):
    async with entry(sockdir) as s:
        s.identity.reset("seen").refuse("seen", "denied", {"why": "owner"})
        await s.feed(s.says(UID, "a"))
        assert len(s.got) == 1 and s.tg.sent == []


# ── агент не отвечает ───────────────────────────────────────────────────────

async def test_a_silent_agent_gets_one_line_a_minute_per_chat_and_a_toast_per_press(sockdir):
    async with entry(sockdir) as s:
        await s.agent.stop()
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(UID, "b"))
        await s.feed(s.presses(UID))
        assert s.got == []
        assert [(m.__api_method__, m.text) for m in s.tg.sent] == [
            ("sendMessage", fail(words.AGENT_SILENT)), ("answerCallbackQuery", toast_cap(words.AGENT_SILENT))]
        s.t += middleware.QUIET_S
        await s.feed(s.says(UID, "c"))
        assert s.tg.names()[-1] == "sendMessage"
        assert nav.live(s.db, UID) is None and meta.zone(s.db) is None, "отказ тронул хранилище"


# ── часы показа ─────────────────────────────────────────────────────────────

async def test_the_clock_of_an_update_uses_the_last_known_zone(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        meta.set_zone(s.db, "Asia/Yekaterinburg")
        await s.feed(s.says(UID, "b"))
        meta.set_zone(s.db, "Nowhere/Never")
        await s.feed(s.says(UID, "c"))
        clocks = [d["clock"] for d in s.got]
        assert [c.now for c in clocks] == [WHEN] * 3
        assert clocks[0].tz == dt.timezone.utc and clocks[1].tz == ZoneInfo("Asia/Yekaterinburg")
        assert clocks[2].tz == dt.timezone.utc


# ── слово маршрута без сети ─────────────────────────────────────────────────

def test_route_and_opening_rules():
    assert middleware.route(who(UID, "admin", "user")) == "admin"
    assert middleware.route(who(UID, "adapter", participant=False)) is None
    assert middleware.route(stranger()) is None

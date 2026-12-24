"""Вход бота (`bot/middleware.py`) через настоящий диспетчер, настоящее соединение и подставного агента: слово роли
по ответу агента, незнакомцу — только команды активации, группы и обновления без пользователя — молча, актор и
ключ обновления, кэш `whoami` и его сброс (активация, «привязки нет», привет соединения, сброс посреди вызова),
отметка «написал» с номером своего бота, «агент не отвечает», часы показа.

Цена ошибки: незнакомец получает ответ (бот выдаёт себя) или экраны; права, отозванные агентом, живут в кэше;
два действия одного обновления под одним ключом; отметка «написал» с чужим номером бота — агент считает диалог
закрытым; при лежащем агенте каждое сообщение — та же строка, а незнакомец узнаёт, что здесь бот; активированный
человек после `/start` остаётся незнакомцем до перезапуска; права, снятые посреди вызова, возвращаются из кэша.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import threading
from zoneinfo import ZoneInfo

import pytest
from aiogram.types import Message

from awgbot.agent.identity import api as identity_api
from awgbot.bot import middleware
from awgbot.bot.place import Place
from awgbot.bot.store import meta, nav
from awgbot.proto.errors import RemoteError
from awgbot.render import chat as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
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


async def test_a_stranger_text_of_only_spaces_is_silent(sockdir):
    async with entry(sockdir, stranger()) as s:
        await s.feed(s.says(UID, " \t "))
        assert s.got == [] and s.tg.sent == []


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


async def test_after_activation_the_next_update_goes_by_the_new_answer(sockdir):
    async with entry(sockdir, stranger()) as s:
        async def act(data):
            s.access.reset("whoami").answer("whoami", who(UID, "user"))   # активация прошла: агент знает пользователя

        s.act = act
        await s.feed(s.says(UID, "/start ABCDEFGH12"))
        s.act = None
        await s.feed(s.presses(UID))
        assert [d["role"] for d in s.got] == ["activation", "client"]


async def test_a_reconnect_drops_the_whole_cache(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(8, "a"))
        old = s.link.held()
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: s.link.held() not in (None, old))
        await s.feed(s.says(UID, "b"))
        await s.feed(s.says(8, "b"))
        assert s.whoami_calls() == 4


async def test_an_answer_that_arrives_after_forget_is_not_cached(sockdir):
    async with entry(sockdir) as s:
        entered, go = threading.Event(), threading.Event()

        def slow(**_):
            entered.set()
            go.wait(LIMIT_S)
            return admin()

        s.access.reset("whoami").answer_with("whoami", slow)
        flight = asyncio.ensure_future(s.feed(s.says(UID, "a")))
        await until(entered.is_set)
        s.gate.forget(None)
        go.set()
        await flight
        s.access.reset("whoami").answer("whoami", admin())
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 2 and len(s.got) == 2


async def test_a_handler_cannot_change_the_cached_answer(sockdir):
    whom = who(UID, "user")
    async with entry(sockdir, whom) as s:
        async def act(data):
            data["who"].roles.append("admin")
            data["who"].held.append("x")

        s.act = act
        await s.feed(s.says(UID, "a"))
        s.act = None
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 1
        assert s.got[1]["who"] == whom and s.got[1]["role"] == "client"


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


async def test_no_seen_for_a_participant_without_a_route_word(sockdir):
    async with entry(sockdir, who(UID, "user", state="none")) as s:
        await s.feed(s.says(UID, "/start"))
        assert s.identity.calls_of("seen") == [] and [d["role"] for d in s.got] == ["activation"]


@pytest.mark.parametrize("outcome", ["unbound", "denied"])
async def test_seen_without_a_binding_makes_the_next_update_ask_again(sockdir, outcome):
    async with entry(sockdir, who(UID, "user")) as s:
        s.identity.reset("seen")
        if outcome == "unbound":
            s.identity.answer("seen", False)
        else:
            s.identity.refuse("seen", "denied", {"why": "owner"})
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 2 and len(s.got) == 2


async def test_a_seen_that_did_not_reach_the_agent_keeps_the_cache(sockdir):
    async with entry(sockdir, who(UID, "user")) as s:
        s.identity.reset("seen").refuse("seen", "internal", {})
        await s.feed(s.says(UID, "a"))
        await s.feed(s.says(UID, "b"))
        assert s.whoami_calls() == 1


async def test_a_refused_seen_does_not_stop_the_update(sockdir):
    async with entry(sockdir) as s:
        s.identity.reset("seen").refuse("seen", "denied", {"why": "owner"})
        await s.feed(s.says(UID, "a"))
        assert len(s.got) == 1 and s.tg.sent == []


# ── агент не отвечает ───────────────────────────────────────────────────────

async def test_a_silent_agent_gets_one_line_a_minute_per_chat_and_a_toast_per_press(sockdir):
    async with entry(sockdir) as s:
        await s.agent.stop()
        await s.feed(s.says(UID, "/start"))
        await s.feed(s.says(UID, "/code ABCDEFGH12"))
        await s.feed(s.presses(UID))
        assert s.got == []
        assert [(m.__api_method__, m.text) for m in s.tg.sent] == [
            ("sendMessage", fail(words.AGENT_SILENT)), ("answerCallbackQuery", toast_cap(words.AGENT_SILENT))]
        s.t += middleware.QUIET_S
        await s.feed(s.says(UID, "/start"))
        assert s.tg.names()[-1] == "sendMessage"
        assert nav.live(s.db, Place(UID)) is None and meta.zone(s.db) is None, "отказ тронул хранилище"


async def test_a_silent_agent_keeps_quiet_on_plain_text_of_someone_not_in_the_cache(sockdir):
    async with entry(sockdir) as s:
        await s.agent.stop()
        await s.feed(s.says(UID, "просто текст"))
        await s.feed(s.says(UID, None, extra={"location": {"latitude": 1.0, "longitude": 2.0}}))
        assert s.got == [] and s.tg.sent == [], "бот выдал себя тому, кого не знает"


# ── часы показа ─────────────────────────────────────────────────────────────

async def test_the_clock_of_an_update_uses_the_last_known_zone(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        meta.set_zone(s.db, "Asia/Yekaterinburg")
        s.gate.forget(None)
        await s.feed(s.says(UID, "b"))
        meta.set_zone(s.db, "Nowhere/Never")
        s.gate.forget(None)
        await s.feed(s.says(UID, "c"))
        clocks = [d["clock"] for d in s.got]
        assert [c.now for c in clocks] == [WHEN] * 3
        assert clocks[0].tz == dt.timezone.utc and clocks[1].tz == ZoneInfo("Asia/Yekaterinburg")
        assert clocks[2].tz == dt.timezone.utc


async def test_the_zone_reads_an_offset_name_and_logs_only_an_unknown_one(sockdir, caplog):
    async with entry(sockdir) as s:
        with caplog.at_level(logging.WARNING, logger="awgbot.bot.middleware"):
            for name in ("UTC+5", "UTC", "Nowhere/Never"):
                meta.set_zone(s.db, name)
                s.gate.forget(None)
                await s.feed(s.says(UID, name))
        plus, utc, unknown = [d["clock"].tz for d in s.got]
        assert plus.utcoffset(WHEN) == dt.timedelta(hours=5)
        assert utc.utcoffset(WHEN) == dt.timedelta(0) and unknown.utcoffset(WHEN) == dt.timedelta(0)
        logged = [r.getMessage() for r in caplog.records if r.name == "awgbot.bot.middleware"]
        assert len(logged) == 1 and "Nowhere/Never" in logged[0], logged


async def test_a_zero_offset_name_is_utc_without_a_log_line_and_an_offset_past_a_day_is_unknown(sockdir, caplog):
    async with entry(sockdir) as s:
        with caplog.at_level(logging.WARNING, logger="awgbot.bot.middleware"):
            for name in ("UTC+0", "UTC-00:00", "UTC+25"):
                meta.set_zone(s.db, name)
                s.gate.forget(None)
                await s.feed(s.says(UID, name))
        zones = [d["clock"].tz for d in s.got]
        assert all(z.utcoffset(WHEN) == dt.timedelta(0) for z in zones), zones
        logged = [r.getMessage() for r in caplog.records if r.name == "awgbot.bot.middleware"]
        assert len(logged) == 1 and "UTC+25" in logged[0], logged


async def test_the_zone_is_kept_in_memory_until_forget_all_and_resolved_once_per_name(sockdir, monkeypatch):
    made: list[str] = []
    real = middleware.show_zone

    def show_zone(name, fallback):
        made.append(name)
        return real(name, fallback)

    monkeypatch.setattr(middleware, "show_zone", show_zone)
    async with entry(sockdir) as s:
        meta.set_zone(s.db, "Asia/Yekaterinburg")
        await s.feed(s.says(UID, "a"))
        meta.set_zone(s.db, "Europe/Moscow")
        await s.feed(s.says(UID, "b"))
        s.gate.forget(f"telegram:{UID}")       # сброс актора пояс не перечитывает
        await s.feed(s.says(UID, "c"))
        s.gate.forget(None)
        await s.feed(s.says(UID, "d"))
        meta.set_zone(s.db, "Asia/Yekaterinburg")
        s.gate.forget(None)
        await s.feed(s.says(UID, "e"))
        zones = [str(d["clock"].tz) for d in s.got]
        assert zones == ["Asia/Yekaterinburg"] * 3 + ["Europe/Moscow", "Asia/Yekaterinburg"]
        assert made == ["Asia/Yekaterinburg", "Europe/Moscow"]


# ── слово маршрута без сети ─────────────────────────────────────────────────

def test_route_and_opening_rules():
    assert middleware.route(who(UID, "admin", "user")) == "admin"
    assert middleware.route(who(UID, "adapter", participant=False)) is None
    assert middleware.route(stranger()) is None
    assert middleware.opening(_message("   ")) is False
    assert middleware.opening(_message("/code@alpha_bot X")) is True


def _message(text):
    return Message.model_validate({"message_id": 1, "date": WHEN, "chat": {"id": UID, "type": "private"}, "text": text})


@pytest.mark.parametrize("whom, viewer", [(admin(), False), (who(UID, "user"), True),
                                          (who(UID, "holder", state="invited"), True), (stranger(), True)],
                         ids=["admin", "user", "holder", "activation"])
async def test_who_gets_the_dates_drawn_by_telegram_is_decided_by_the_role(sockdir, whom, viewer):
    async with entry(sockdir, whom) as s:
        await s.feed(s.says(UID, "/start"))
        assert [d["clock"].viewer for d in s.got] == [viewer]


async def test_the_gateways_mark_comes_from_the_store_held_till_forget_and_costs_no_agent_call(sockdir):
    async with entry(sockdir) as s:
        await s.feed(s.says(UID, "a"))
        meta.set_gateways(s.db, True)
        await s.feed(s.presses(UID))
        s.gate.forget(None)
        await s.feed(s.says(UID, "b"))
        meta.set_gateways(s.db, False)
        s.gate.forget(f"telegram:{UID}")
        await s.feed(s.says(UID, "c"))
        s.gate.forget(None)
        await s.feed(s.says(UID, "d"))
        assert [d["gateways"] for d in s.got] == [False, False, True, True, False], \
            "признака не было — нет; держится до сброса всех, сброс актора его не трогает"
        ops = {op for op, _ in s.agent.actors}
        assert ops and all(op.endswith(("whoami", "seen")) for op in ops), f"показ читал агента ради признака: {ops}"

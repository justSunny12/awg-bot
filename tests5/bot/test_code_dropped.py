"""Аккаунты, снятые кодом администратора «заменить» (`identity.claim` → `Claimed.dropped`), над подставным агентом:
каждому снятому аккаунту Telegram бот пишет одно сообщение со «скрыть» и убирает его живое меню; код «добавить»
никому не пишет; отказ доставки одному снятому не мешает ни другим, ни ответу новому администратору; предъявившему
это сообщение не уходит; повтор кода второго сообщения не даёт.

Цена ошибки: прежний аккаунт администратора не знает, что доступ переведён, и держит в чате кнопки администратора,
которые больше ничего не открывают; заблокированный бот у прежнего аккаунта оставляет нового администратора без
главной; новый администратор получает о себе «этот аккаунт больше не администратор».
"""
from __future__ import annotations

import logging
from typing import Any

import pytest

from awgbot.agent.identity.model import Binding, Claimed
from awgbot.bot import routers
from awgbot.bot.handlers import home
from awgbot.bot.keyboards import common as common_kb
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render import service as service_words
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import admin, entry, stranger
from tests5.kit.tg import forbidden, ok

UID = 7                                             # аккаунт, предъявивший код
UID2 = 8                                            # второй незнакомец с тем же кодом
OLD, OLDER = 41, 42                                 # аккаунты администратора, снятые «заменить»
WHEN = "2026-09-15T12:00:00+05:00"


def _binding(subject: int | str, provider: str = "telegram") -> Binding:
    return Binding(provider=provider, subject=str(subject), label="", handle="", seen_at=None, seen_by=None,
                   created_at=WHEN)


def _claimed(change: str, *dropped: Binding) -> Claimed:
    return Claimed(purpose="admin", participant=1, fresh=False, target=None, change=change, dropped=list(dropped))


@pytest.fixture
def mains(monkeypatch) -> list[str]:
    seen: list[str] = []

    async def main(**_: Any) -> tuple[str, Any]:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        seen.append("admin")
        return "main admin", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="admin",
                                                                                         callback_data="x:admin")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return seen


def _dp(s):
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)


def _became_admin(s, *after: Any) -> None:
    """Первый ответ — входу (незнакомец), второй — после кода (администратор), дальше — `after`, затем снова
    администратор."""
    seen = iter([stranger(UID), admin(UID), *after])
    s.access.reset("whoami").answer_with("whoami", lambda *_, **__: next(seen, admin(UID)))


def _to(s, chat: int) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == "sendMessage" and m.chat_id == chat]


def _blocked(*chats: int):
    """`sendMessage` в эти чаты — 403 «бот заблокирован», прочие — как обычно."""
    refused, fine = forbidden(), ok({"message_id": 900, "date": 0, "chat": {"id": UID, "type": "private"},
                                     "from": {"id": 1, "is_bot": True, "first_name": "Alpha"}, "text": "m"})

    async def reply(tg, bot, method):
        return await (refused if method.chat_id in chats else fine)(tg, bot, method)
    return reply


async def test_the_replace_tells_each_dropped_account_once_and_takes_its_menu_and_what_was_issued(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", _claimed("replaced", _binding(OLD), _binding(OLDER)))
        _became_admin(s)
        await s.db.run(lambda db: content.add(db, Place(OLD), 540, issued=1_790_000_000))
        await s.db.run(nav.touch, Place(OLD), 555)
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AREPLACE01"))
        for chat in (OLD, OLDER):
            got = _to(s, chat)
            assert [(m.text, m.reply_markup) for m in got] == [(service_words.DROPPED, common_kb.hide_only())], \
                f"снятому аккаунту {chat} — не одно сообщение со «скрыть»"
        assert any(m.__api_method__ == "deleteMessage" and (m.chat_id, m.message_id) == (OLD, 555)
                   for m in s.tg.sent), "живое меню снятого аккаунта осталось в чате"
        assert any(m.__api_method__ == "deleteMessages" and (m.chat_id, list(m.message_ids)) == (OLD, [540])
                   for m in s.tg.sent), "код приглашения, выданный снятому аккаунту, остался в чате"
        assert await s.db.run(nav.live, Place(OLD)) is None and await s.db.run(content.pop, Place(OLD)) == []
        assert mains == ["admin"], "новый администратор не получил главную"
        assert all(m.text != service_words.DROPPED for m in _to(s, UID))


async def test_the_add_tells_nobody_else(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", _claimed("added"))
        _became_admin(s)
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AADDCODE01"))
        assert {m.chat_id for m in s.tg.sent if m.__api_method__ == "sendMessage"} <= {UID}
        assert mains == ["admin"]


async def test_a_refused_delivery_spoils_neither_the_others_nor_the_answer(sockdir, mains, caplog):
    async with entry(sockdir, stranger(UID)) as s:
        s.tg.reset("sendMessage").on("sendMessage", _blocked(OLD))
        s.identity.answer("claim", _claimed("replaced", _binding(OLD), _binding(OLDER)))
        _became_admin(s)
        with caplog.at_level(logging.INFO, logger="awgbot.bot.handlers.code"):
            await _dp(s).feed_update(s.bot, s.says(UID, "/start AREPLACE01"))
        assert len(_to(s, OLD)) == 1 and [m.text for m in _to(s, OLDER)] == [service_words.DROPPED]
        assert mains == ["admin"], "отказ доставки снятому оставил нового администратора без главной"
        said = [r.getMessage() for r in caplog.records if r.name == "awgbot.bot.handlers.code"]
        assert said and not any(str(OLD) in line for line in said), f"номер аккаунта в журнале: {said}"


async def test_the_presenter_and_not_telegram_accounts_are_not_told(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", _claimed("replaced", _binding(UID), _binding("root", "cli"), _binding(OLD)))
        _became_admin(s)
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AREPLACE01"))
        assert all(m.text != service_words.DROPPED for m in _to(s, UID)), "предъявившему сказано, что он снят"
        assert {m.chat_id for m in s.tg.sent if m.__api_method__ == "sendMessage"} <= {UID, OLD}
        assert len(_to(s, OLD)) == 1


async def test_the_same_code_again_tells_nobody_a_second_time(sockdir, mains):
    """Принятый код погашен: второй незнакомец с ним получает отказ агента, и снятым никто больше не пишет."""
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", _claimed("replaced", _binding(OLD))).refuse("claim", "failed",
                                                                               {"why": "code_unknown"})
        _became_admin(s, stranger(UID2))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start AREPLACE01"))
        await _dp(s).feed_update(s.bot, s.says(UID2, "/start AREPLACE01"))
        assert len(s.identity.calls_of("claim")) == 2, "второе предъявление не дошло до агента"
        assert len(_to(s, OLD)) == 1, "повтор кода второй раз сказал снятому аккаунту"

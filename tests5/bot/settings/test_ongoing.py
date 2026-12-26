"""Долгое действие: меню сразу свободно, ход — своим сообщением, итог правится в него; не правится — приходит новым;
отказ говорится там же; хозяин перечитан, если человек никуда не ушёл.

Цена ошибки: переезд начат, а администратор видит «Создаю…» до перезапуска; итог лёг на экран, который он уже открыл;
отказ пропал — повторяют вслепую.
"""
from __future__ import annotations

import asyncio

import pytest
from aiogram import Router

from awgbot.bot import errors, ongoing, screens
from awgbot.bot.agent import VIA
from awgbot.bot.callbacks import HideCB, SetCB
from awgbot.bot.handlers.admin import settings as settings_screens
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt import rich
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MID, stand
from tests5.kit.tg import bad

GOING, DONE, HOST = "Делаю…", "Готово", "хозяин"


@pytest.fixture
def work(monkeypatch):
    """Кнопка `set:probe:do:go` зовёт долгое действие; ворота держат его, `said` и `fails` — чем кончится."""
    class Work:
        gate = asyncio.Event()
        started = asyncio.Event()
        said: str | None = DONE
        fails: RemoteError | None = None
        words: str | None = None
        new = False
        reads = 0
    w = Work()
    w.gate, w.started = asyncio.Event(), asyncio.Event()
    w.gate.set()

    async def screen(_ref, **_):
        w.reads += 1
        return rich.para(f"{HOST} {w.reads}"), None

    async def act():
        w.started.set()
        await w.gate.wait()
        if w.fails is not None:
            raise w.fails
        return 5

    async def words(got):
        assert got == 5
        return w.said

    async def on_go(cb, state, db, **data):
        await ongoing.run(cb, db, ("probe", 0), data, going=GOING, act=act, said=words, refused=lambda e: w.words, new=w.new,
                          state=state)
    make = settings_screens.make_router

    def with_probe():
        router, own = make(), Router(name="probe")
        own.callback_query(SetCB.filter())(on_go)
        router.include_router(own)
        return router
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))
    screens.register("probe", screen, role=ADMIN)
    monkeypatch.setattr(settings_screens, "make_router", with_probe)
    return w


GO = SetCB(sec="probe", act="do", key="go")


def _own(h) -> list[tuple[str, str]]:
    """(метод, текст) хода и итога: сообщения не меню."""
    return [(m.__api_method__, m.text) for m in h.s.tg.sent if getattr(m, "text", None) and m.__api_method__ in (
        "sendMessage", "editMessageText") and getattr(m, "message_id", None) != MID]


def _menu(h) -> str:
    """Живое меню, как стоит сейчас."""
    return [m.rich_message.html for m in h.s.tg.sent if getattr(m, "message_id", None) == MID and getattr(m, "rich_message", None)][-1]


async def test_the_menu_is_free_at_once_and_the_outcome_replaces_the_progress(sockdir, work):
    async with stand(sockdir) as h:
        work.gate.clear()
        press = asyncio.create_task(h.press(GO))
        await asyncio.wait_for(work.started.wait(), 10)
        assert f"{HOST} 1" in _menu(h) and h.answers == [("", False)] and _own(h) == [("sendMessage", GOING)]
        work.gate.set()
        await press
        assert _own(h)[1:] == [("editMessageText", DONE)] and f"{HOST} 2" in _menu(h)


async def test_the_progress_can_be_hidden_from_the_start(sockdir, work):
    async with stand(sockdir) as h:
        await h.press(GO)
        sent = next(m for m in h.s.tg.sent if getattr(m, "text", None) == GOING)
        assert [b.callback_data for row in sent.reply_markup.inline_keyboard for b in row] == [HideCB().pack()]


async def test_a_person_who_moved_on_keeps_the_screen_they_opened(sockdir, work):
    async with stand(sockdir) as h:
        work.gate.clear()
        press = asyncio.create_task(h.press(GO))
        await asyncio.wait_for(work.started.wait(), 10)
        await h.press(SetCB(sec=kb.MONITOR))
        opened = _menu(h)
        work.gate.set()
        await press
        assert _menu(h) == opened and work.reads == 1 and _own(h)[-1] == ("editMessageText", DONE)


async def test_an_outcome_that_cannot_replace_the_progress_comes_anew(sockdir, work):
    async with stand(sockdir) as h:
        h.s.tg.reset("editMessageText").on("editMessageText", bad("message to edit not found"))
        await h.press(GO)
        assert ("sendMessage", DONE) in _own(h)


async def test_an_outcome_without_words_takes_the_progress_away(sockdir, work):
    work.said = None
    async with stand(sockdir) as h:
        await h.press(GO)
        assert _own(h) == [("sendMessage", GOING)]
        assert any(m.__api_method__.startswith("deleteMessage") for m in h.s.tg.sent)


@pytest.mark.parametrize("words", ["⚠️ Не вышло: занято", None])
async def test_a_refusal_is_told_in_the_same_message(sockdir, work, words):
    work.fails, work.words = RemoteError("timeout", {}, via=VIA), words
    async with stand(sockdir) as h:
        await h.press(GO)
        assert _own(h)[-1] == ("editMessageText", words or errors.line(errors.kind_of(work.fails)))
        assert f"{HOST} 2" in _menu(h)


async def test_a_press_off_the_menu_brings_the_host_anew_and_rereads_it_there(sockdir, work):
    """Кнопка уведомления: хозяин — новым меню ниже, уведомление теряет кнопку, перечитанный хозяин — в новое меню."""
    work.new = True
    async with stand(sockdir) as h:
        await h.press(GO, mid=MID + 1)
        sent = h.s.tg.sent
        assert any(m.__api_method__ == "editMessageReplyMarkup" and m.message_id == MID + 1 for m in sent)
        assert not any(m.__api_method__ == "editMessageText" and m.message_id in (MID, MID + 1) for m in sent)
        assert any(m.__api_method__ == "sendRichMessage" and f"{HOST} 1" in _card.body(m) for m in sent)
        assert any(m.__api_method__ == "editMessageText" and f"{HOST} 2" in _card.body(m) for m in sent)
        assert _own(h)[-1] == ("editMessageText", DONE) and work.reads == 2

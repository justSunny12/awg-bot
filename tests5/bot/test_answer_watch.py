"""Сторож ответа на нажатие во входе (`middleware.Gate`, `tg/answers`) через настоящий диспетчер: нажатию, на которое
за `ANSWER_S` никто не ответил, бот отвечает сам; ответ на нажатие — один, кто бы ни ответил первым; сторож снимается
с концом обработки и его сбой обработчику не мешает.

Цена ошибки: без сторожа долгое действие оставляет нажатие без ответа — Telegram к 15-й секунде ответ отвергает, и
исход теряется молча; второй ответ API принимает, но человек его не видит — исход, сказанный им, пропал бы.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.bot import errors, middleware
from awgbot.bot.callbacks import HideCB
from awgbot.bot.tg import answers
from awgbot.bot.tg import session as tg_session
from awgbot.render import chat as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import bad

UID = 7


class Ring:
    """Пауза сторожа: стоит, пока тест её не отпустит, — подставное время вместо стенных часов."""

    def __init__(self) -> None:
        self.asked: list[float] = []
        self.go = asyncio.Event()

    async def __call__(self, seconds: float) -> None:
        self.asked.append(seconds)
        await self.go.wait()


def told(s) -> list[tuple[int, str, str | None]]:
    """Сообщения «⚠️ …» отказа: (чат, текст, данные единственной кнопки)."""
    out = []
    for m in s.tg.sent:
        if m.__api_method__ == "sendMessage":
            rows = m.reply_markup.inline_keyboard if m.reply_markup is not None else []
            out.append((m.chat_id, m.text, rows[0][0].callback_data if len(rows) == 1 and len(rows[0]) == 1 else None))
    return out


def said(s) -> list[tuple[str, str | None]]:
    return [(m.callback_query_id, m.text) for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]


async def turns(n: int = 5) -> None:
    """Дать циклу пройти `n` оборотов: разбуженный сторож успевает решить."""
    for _ in range(n):
        await asyncio.sleep(0)


async def test_the_watch_answers_once_a_press_nobody_answered_and_a_late_answer_does_not_go(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        done: list[bool] = []

        async def act(data):
            ring.go.set()
            await until(lambda: said(s) != [])
            await data["event_update"].callback_query.answer("готово")     # после сторожа — не ошибка
            done.append(True)
        s.act = act
        press = s.presses(UID)
        await s.feed(press)
        assert ring.asked == [middleware.ANSWER_S] and middleware.ANSWER_S < 10
        assert said(s) == [(press.callback_query.id, words.WORKING)] and done == [True]


async def test_a_handler_that_answered_first_leaves_the_watch_silent(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            await data["event_update"].callback_query.answer("готово")
            ring.go.set()
            await turns()
        s.act = act
        await s.feed(s.presses(UID))
        assert [t for _, t in said(s)] == ["готово"]


async def test_an_answer_taken_by_the_handler_is_not_overtaken_by_the_watch(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            cb = data["event_update"].callback_query
            assert answers.take(cb.id)                         # как `show.tell`: взял, показывает экран
            ring.go.set()
            await turns()
            await cb.answer("готово")
        s.act = act
        await s.feed(s.presses(UID))
        assert [t for _, t in said(s)] == ["готово"]


@pytest.mark.parametrize("gap", range(4))
async def test_the_watch_and_the_handler_at_once_give_one_answer(sockdir, gap):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            ring.go.set()
            await turns(gap)
            await data["event_update"].callback_query.answer("готово")
            await turns()
        s.act = act
        await s.feed(s.presses(UID))
        assert len(said(s)) == 1


async def test_the_watch_goes_with_the_end_of_the_handling(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            await until(lambda: ring.asked != [])
        s.act = act
        await s.feed(s.presses(UID))
        ring.go.set()
        await turns()
        assert said(s) == [] and ring.asked == [middleware.ANSWER_S]


async def test_a_failed_watch_answer_does_not_stop_the_handler(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        s.tg.reset("answerCallbackQuery").on("answerCallbackQuery", bad("query is too old"))
        done: list[bool] = []

        async def act(data):
            ring.go.set()
            await until(lambda: said(s) != [])
            await turns()
            done.append(True)
        s.act = act
        await s.feed(s.presses(UID))
        assert done == [True] and [t for _, t in said(s)] == [words.WORKING]


async def test_a_refusal_after_the_watch_comes_as_a_message_with_hide_once(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            ring.go.set()
            await until(lambda: said(s) != [])
            cb = data["event_update"].callback_query
            await errors.tell(cb, "Служба хоста занята — повтори позже")    # окно раздела
            raise RuntimeError("boom")                                      # и отказ входа — того же нажатия
        s.act = act
        await s.feed(s.presses(UID))
        assert [t for _, t in said(s)] == [words.WORKING]
        assert told(s) == [(UID, fail(toast_cap("Служба хоста занята — повтори позже")), HideCB().pack())]


@pytest.mark.parametrize("late", [
    lambda cb: cb.answer(toast_cap(words.STALE), show_alert=True),          # устаревшая кнопка
    lambda cb: cb.answer(),                                                 # повтор доставки
    lambda cb: cb.answer("готово"),                                         # удача всплывашкой
], ids=["stale", "repeat", "toast"])
async def test_a_stale_or_repeat_or_plain_toast_after_the_watch_stays_silent(sockdir, late):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            ring.go.set()
            await until(lambda: said(s) != [])
            await late(data["event_update"].callback_query)
        s.act = act
        await s.feed(s.presses(UID))
        assert [t for _, t in said(s)] == [words.WORKING] and told(s) == []


async def test_a_refusal_before_the_watch_is_a_window_and_no_message(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            raise RuntimeError("boom")
        s.act = act
        await s.feed(s.presses(UID))
        assert [t for _, t in said(s)] == [errors.toast("internal")] and told(s) == []


async def test_two_presses_under_one_message_get_one_answer_each(sockdir):
    ring = Ring()
    async with entry(sockdir, wait=ring) as s:
        async def act(data):
            await until(lambda: len(ring.asked) == 2)
            ring.go.set()
            await until(lambda: len(said(s)) == 2)
            await data["event_update"].callback_query.answer("готово")
        s.act = act
        first, second = s.presses(UID, mid=500), s.presses(UID, mid=500)
        await asyncio.gather(s.feed(first), s.feed(second))
        assert sorted(said(s)) == sorted([(first.callback_query.id, words.WORKING),
                                          (second.callback_query.id, words.WORKING)])


def test_the_bot_session_puts_the_guard_first_and_only_once():
    sess = tg_session.make()
    answers.guard(sess)
    assert isinstance(sess.middleware[0], answers.Guard)
    assert sum(isinstance(m, answers.Guard) for m in sess.middleware) == 1

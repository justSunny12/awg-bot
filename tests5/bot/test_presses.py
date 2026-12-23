"""Нажатия, которые сейчас обрабатываются: «раньше» — только пришедшее раньше под тем же сообщением того же чата и ещё
не кончившееся, в том числе кончившееся срывом; два нажатия одной устаревшей кнопки подряд дают одну главную.

Цена ошибки: двойное нажатие оставляет в чате два живых меню; нажатие, помеченное навсегда, делает кнопки сообщения
немыми; двойное нажатие устаревшей кнопки не показывает главной вовсе.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.bot import presses, show
from awgbot.bot.handlers import stale
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.render import chat as words
from tests5.bot._chat import telegram
from tests5.bot.test_stale_hide import Main, menu

CH = 7


def _cb(cid: str, chat: int = CH, mid: int = 5, bot: int = 1) -> Any:
    return SimpleNamespace(id=cid, bot=SimpleNamespace(id=bot),
                           message=SimpleNamespace(chat=SimpleNamespace(id=chat), message_id=mid))


def test_only_the_press_that_came_later_sees_an_earlier_one():
    first, second = _cb("a"), _cb("b")
    with presses.running(first):
        assert not presses.earlier(first)
        with presses.running(second):
            assert presses.earlier(second) and not presses.earlier(first)
    assert not presses.earlier(second)


def test_the_later_one_becomes_first_when_the_earlier_is_over():
    first, second = presses.running(_cb("a")), presses.running(_cb("b"))
    first.__enter__()
    second.__enter__()
    first.__exit__(None, None, None)
    assert not presses.earlier(_cb("b"))
    second.__exit__(None, None, None)
    assert presses._running == {}


@pytest.mark.parametrize("other", [_cb("b", mid=6), _cb("b", chat=8), _cb("b", bot=2)], ids=["message", "chat", "bot"])
def test_another_message_chat_or_bot_is_not_the_same_place(other):
    with presses.running(_cb("a")), presses.running(other):
        assert not presses.earlier(other)


def test_a_broken_press_leaves_no_mark():
    with pytest.raises(RuntimeError), presses.running(_cb("a")):
        raise RuntimeError
    assert presses._running == {}


def test_a_press_without_a_message_is_not_marked():
    cb = SimpleNamespace(id="a", bot=SimpleNamespace(id=1), message=None)
    with presses.running(cb):
        assert not presses.earlier(cb) and presses._running == {}


async def test_a_double_tap_on_a_stale_button_shows_one_main(tmp_path):
    db = open_store(tmp_path / "ui")
    try:
        bot, tg = telegram()
        old = await show.send_menu_to(bot, db, Place(CH), "old", menu())
        main = Main(db)

        async def press(data: str) -> None:
            cb = tg.press(CH, old).model_copy(update={"id": data}).as_(bot)
            with presses.running(cb):
                await asyncio.sleep(0)                       # оба нажатия уже пришли
                await stale.answer_stale(cb, main)
        await asyncio.gather(press("a"), press("b"))
        assert len(main.calls) == 1 and tg.alive(CH) == [nav.live(db, Place(CH))]
        assert sorted(t or "" for t in tg.toasts) == ["", words.STALE_MENU]
    finally:
        db.close()

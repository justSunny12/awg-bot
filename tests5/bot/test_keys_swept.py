"""Ключ, выданный без выхода (внутри гайда), уходит вместе с меню под ним — каким бы путём меню ни сменилось
(`bot/show.sweep_keys`): новое меню сообщением, экран по ссылке на месте живого, экран на сообщении уведомления,
картинка. Присланный после прежнего меню ключ остаётся: шаг, который приходит под ним, его не убирает.

Цена ошибки: ссылка или QR с закрытым ключом остаётся в истории чата, и через 48 часов Telegram его уже не удалит; ключ
исчезает раньше, чем человек его скопировал.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import media, show
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav, open_store
from tests5.bot._chat import telegram

CH = 7
HERE = Place(CH)
KB = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="a", callback_data="b")]])


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


async def _given(bot: Any, tg: Any, db: Any) -> tuple[int, int, int]:
    """(ключ, прочее служебное, живой шаг под ними)."""
    key = tg.post(CH, "vpn://DUMMY")
    content.add(db, HERE, key, issued=True)
    other = tg.post(CH, "создано")
    content.add(db, HERE, other)
    return key, other, await show.send_menu_to(bot, db, HERE, "step", KB)


async def _anew(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.send_menu_to(bot, db, HERE, "main", KB)


async def _by_link(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.show_parts(tg.says(CH), db, "screen", KB)


async def _on_a_notice(bot: Any, tg: Any, db: Any, step: int) -> None:
    await show.edit_nav(tg.press(CH, tg.post(CH, "notice", KB)), db, "screen", KB)


async def _picture_on_a_notice(bot: Any, tg: Any, db: Any, step: int) -> None:
    await media.screen(tg.press(CH, tg.post(CH, "notice", KB)), db, "screen", KB, "f")


@pytest.mark.parametrize("leave", [_anew, _by_link, _on_a_notice, _picture_on_a_notice])
async def test_the_key_leaves_with_the_menu_that_stood_under_it(db, leave):
    bot, tg = telegram()
    key, other, step = await _given(bot, tg, db)
    assert tg.has(CH, key), "шаг под ключом сам его не убирает"
    await leave(bot, tg, db, step)
    assert not tg.has(CH, key) and tg.has(CH, other), "прочее служебное ждёт выхода в меню"
    assert content.pop(db, HERE) == [other]


async def test_the_same_menu_edited_in_place_keeps_the_key(db):
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    await show.edit_nav(tg.press(CH, step), db, "back", KB)
    assert tg.has(CH, key)


async def test_a_key_that_came_after_the_previous_menu_stays(db):
    bot, tg = telegram()
    old, _, step = await _given(bot, tg, db)
    fresh = tg.post(CH, "vpn://DUMMY2")
    content.add(db, HERE, fresh, issued=True)
    await show.send_menu_to(bot, db, HERE, "step 2", KB)
    assert not tg.has(CH, old) and tg.has(CH, fresh)
    assert nav.live(db, HERE) not in (step, None)


async def test_a_menu_the_caller_removes_itself_takes_the_keys_too(db):
    bot, tg = telegram()
    key, _, step = await _given(bot, tg, db)
    await show.send_menu_to(bot, db, HERE, "next", KB, keep=step)
    assert not tg.has(CH, key) and tg.chats[CH][step]["kb"] is not None, "нажатое не тронуто: его убирает вызывающий"

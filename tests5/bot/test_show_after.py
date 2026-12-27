"""Экран после действия — помощники показа и данные обновления для сборщиков.

Свойства: реестр снимает служебные имена данных обновления (бот, номер чата), названное вызывающим — поверх;
«на месте» — цель на месте нажатого, затем всплывашка исхода; цель не собралась (нет экрана, отказ чтения, упавший
сборщик) — главная на месте, исход сказан; не собралась и она — нажатое без кнопок (со словами следа `trace` — след
из них), всплывашка всё равно; «след и новым» — всплывашка, нажатое — след без кнопок, цель новым сообщением и
живым меню; цель не собралась — главная новым; не собралось ничего — остаётся след, нового сообщения нет; цель
видом реестра получает данные обновления без служебных имён.

Цена ошибки: действие выполнено, а человек не узнаёт об этом (экран не собрался — тишина) или жмёт кнопку уже
исполненного действия второй раз; падение сборщика превращается в «не выполнено».
"""
from __future__ import annotations

import logging
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import outcome, screens, show
from awgbot.bot.callbacks import HideCB
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._chat import telegram

CH = 7
TOAST = "t"


def menu(label: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=label)]])


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture
def chat():
    return telegram()


@pytest.fixture
def mains(monkeypatch) -> list[dict[str, Any]]:
    """Главная роли: собирается, пока список ответов не пуст (`None` — не собралась); данные сборщика записаны."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(screens, "_BUILDERS", {})

    async def main(ref: int, **ctx: Any) -> Any:
        calls.append(ctx)
        return None if ctx.get("no_main") else ("main", menu("main"))
    screens.register("main", main)
    return calls


def _text(tg, mid: int) -> str:
    return str(tg.chats[CH][mid]["text"])


async def _pressed(bot, tg, db) -> tuple[Any, int]:
    mid = await show.send_menu_to(bot, db, Place(CH), "action", menu("do"))
    return tg.press(CH, mid), mid


async def _target() -> Any:
    return "target", menu("t")


async def _none() -> Any:
    return None


async def _refused() -> Any:
    raise RemoteError("unavailable", {})


def test_the_registry_strips_the_service_names_and_what_the_caller_names_wins():
    assert screens.context({"bot": 1, "place": Place(2), "role": "a", "db": 3}, place=Place(9), db=4) == {
        "role": "a", "db": 4, "place": Place(9)}


async def test_here_puts_the_target_in_place_and_says_the_outcome_after_it(chat, db, mains):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_here(cb, db, _target, {"bot": bot, "place": Place(CH)}, toast=TOAST)
    assert _text(tg, mid) == "target" and tg.alive(CH) == [mid] and tg.toasts == [TOAST]
    assert tg.names()[-2:] == ["editMessageText", "answerCallbackQuery"] and mains == []


@pytest.mark.parametrize("target", [_none, _refused], ids=["no_screen", "refused"])
async def test_here_without_the_target_is_the_main_in_place_and_the_outcome_is_said(chat, db, mains, target,
                                                                                   caplog):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    with caplog.at_level(logging.WARNING, logger=show.__name__):
        await outcome.done_here(cb, db, target, {"bot": bot, "role": "admin"}, toast=TOAST, trace="n")
    assert _text(tg, mid) == "main" and tg.toasts == [TOAST], "след — только когда не собралась и главная"
    assert mains == [{"role": "admin", "place": Place(CH), "db": db}]
    assert bool(caplog.records) is (target is _refused)


async def test_here_without_anything_leaves_the_outcome_and_no_buttons_of_the_action(chat, db, mains):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_here(cb, db, _none, {"no_main": True}, toast=TOAST)
    assert tg.alive(CH) == [] and _text(tg, mid) == "action" and tg.toasts == [TOAST]
    assert len(mains) == 1


async def test_here_without_anything_leaves_the_trace(chat, db, mains):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_here(cb, db, _none, {"no_main": True}, trace="n")
    assert tg.alive(CH) == [] and _text(tg, mid) == "n" and tg.toasts == [None]


@pytest.mark.parametrize("fail, alert", [("", False), ("no", True)], ids=["done", "refused"])
async def test_a_refusal_with_nothing_to_show_is_a_window_and_not_a_passing_toast(chat, db, mains, fail, alert):
    bot, tg = chat
    cb, _ = await _pressed(bot, tg, db)
    await outcome.done_here(cb, db, _none, {"no_main": True}, toast=TOAST, fail=fail)
    assert [(m.text, m.show_alert) for name, m in tg.calls if name == "answerCallbackQuery"] == [
        (toast_cap(fail) if fail else TOAST, alert)]


async def test_anew_leaves_a_notice_its_link_and_hide_without_empty_rows(chat, db, mains):
    """Нажато уведомление, а не меню: из его кнопок уходит только исполненное действие."""
    bot, tg = chat
    link = InlineKeyboardButton(text="l", url="https://a.example")
    hide = InlineKeyboardButton(text="h", callback_data=HideCB().pack())
    await show.send_menu_to(bot, db, Place(CH), "live", menu("m"))
    mid = tg.post(CH, "notice", InlineKeyboardMarkup(inline_keyboard=[*menu("do").inline_keyboard, [link], [hide]]))
    await outcome.done_anew(tg.press(CH, mid), db, _target, {}, toast=TOAST)
    left = [[b.text for b in row] for row in tg.chats[CH][mid]["kb"].inline_keyboard]
    assert _text(tg, mid) == "notice" and left == [["l"], ["h"]]


async def test_anew_sends_the_target_in_place_of_the_pressed_menu_and_says_the_outcome(chat, db, mains):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_anew(cb, db, _target, {}, toast=TOAST)
    live = nav.live(db, Place(CH))
    assert tg.toasts == [TOAST] and not tg.has(CH, mid) and live != mid
    assert tg.alive(CH) == [live] and _text(tg, live) == "target" and mains == []


@pytest.mark.parametrize("target", [_none, _refused], ids=["no_screen", "refused"])
async def test_anew_without_the_target_sends_the_main(chat, db, mains, target):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_anew(cb, db, target, {"place": Place(1)}, toast=TOAST, role="admin")
    live = nav.live(db, Place(CH))
    assert not tg.has(CH, mid) and tg.alive(CH) == [live] and _text(tg, live) == "main"
    assert mains == [{"role": "admin", "place": Place(CH), "db": db}] and tg.toasts == [TOAST]


async def test_anew_without_anything_says_the_outcome_and_dims_the_pressed_menu(chat, db, mains):
    bot, tg = chat
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_anew(cb, db, _none, {"no_main": True}, toast=TOAST)
    assert tg.alive(CH) == [] and list(tg.chats[CH]) == [mid] and _text(tg, mid) == "action"
    assert tg.toasts == [TOAST] and tg.names().count("sendMessage") == 1


async def test_a_target_of_the_registry_gets_the_update_data_without_the_service_names(chat, db, mains):
    bot, tg = chat
    seen: list[tuple[int, dict[str, Any]]] = []

    async def card(ref: int, **ctx: Any) -> Any:
        seen.append((ref, ctx))
        return "card", menu("c")
    screens.register("cl", card)
    cb, mid = await _pressed(bot, tg, db)
    await outcome.done_here(cb, db, ("cl", 5), {"bot": bot, "place": Place(1), "role": "admin"}, link="L")
    assert seen == [(5, {"role": "admin", "place": Place(CH), "link": "L", "db": db})] and _text(tg, mid) == "card"

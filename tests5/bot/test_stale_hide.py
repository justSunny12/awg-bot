"""Устаревшая кнопка и «Скрыть» — через настоящий диспетчер aiogram.

Свойства: устаревшая — всплывашка каркаса, кнопки под сообщением прочь, главная роли позвана один раз
в чат нажатия и получает данные обновления; отказ снятия кнопок — главная всё равно; нажатие без
сообщения — гасить нечего, главная в личный чат нажавшего; под недоступным сообщением — гашение его;
маршрутизатор устаревшей ловит только то, что не взял никто раньше. «Скрыть» — сообщение удалено, было живым меню — указатель
снят; отказ удаления — молча, ответ на нажатие есть.

Цена ошибки: кнопка прежней версии крутит спиннер; скрытое меню остаётся указателем и следующий
показ правит пустоту; «Скрыть» без ответа — спиннер до таймаута Telegram.
"""
from __future__ import annotations

import pytest
from aiogram import Dispatcher, F, Router
from aiogram.types import CallbackQuery, InaccessibleMessage, InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import show
from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.handlers import hide, stale
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.render import chat as words
from tests5.bot._chat import telegram

CH = 7


def menu(label: str = "a") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=label)]])


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture
def chat():
    return telegram()


class Main:
    """Главная роли: новым сообщением через помощник показа, вызовы записаны."""

    def __init__(self, db):
        self.db = db
        self.calls: list[tuple[Place, dict]] = []

    async def __call__(self, bot, place, **ctx):
        self.calls.append((place, ctx))
        await show.send_menu_to(bot, self.db, place, "main", menu("main"))


def dispatcher(main) -> tuple[Dispatcher, list[str]]:
    taken: list[str] = []
    section = Router(name="section")

    @section.callback_query(F.data == "known")
    async def known(cb: CallbackQuery) -> None:
        taken.append(cb.data or "")
        await cb.answer()

    dp = Dispatcher()
    dp.include_router(hide.make_router())
    dp.include_router(section)
    dp.include_router(stale.make_router(main))
    return dp, taken


# ── устаревшая кнопка ───────────────────────────────────────────────────

async def test_answer_stale_toasts_dims_and_shows_main_once(chat, db):
    bot, tg = chat
    old = await show.send_menu_to(bot, db, Place(CH), "old", menu())
    main = Main(db)
    await stale.answer_stale(tg.press(CH, old), main, role="admin")
    assert tg.toasts == [words.STALE_MENU]
    assert main.calls == [(Place(CH), {"role": "admin"})]
    assert tg.alive(CH) == [nav.live(db, Place(CH))] and nav.live(db, Place(CH)) != old


async def test_answer_stale_shows_main_when_buttons_cannot_be_removed(chat, db):
    bot, tg = chat
    old = await show.send_menu_to(bot, db, Place(CH), "old", menu())
    tg.fail["editMessageReplyMarkup"] = ["Bad Request: message to edit not found"]
    main = Main(db)
    await stale.answer_stale(tg.press(CH, old), main)
    assert len(main.calls) == 1 and tg.toasts == [words.STALE_MENU]


def _press(bot, message=None):
    """Нажатие человека CH: без сообщения (Telegram прислал `inline_message_id`) или с данным сообщением."""
    cb = {"id": "q1", "from": {"id": CH, "is_bot": False, "first_name": "P"}, "chat_instance": "ci", "data": "x"}
    if message is None:
        cb["inline_message_id"] = "im1"
    else:
        cb["message"] = message
    return CallbackQuery.model_validate(cb, context={"bot": bot})


async def test_answer_stale_without_a_message_dims_nothing_and_shows_main_in_the_persons_chat(chat, db):
    bot, tg = chat
    main = Main(db)
    await stale.answer_stale(_press(bot), main, role="admin", bot=bot)
    assert tg.toasts == [words.STALE_MENU]
    assert "editMessageReplyMarkup" not in [name for name, _ in tg.calls]
    assert main.calls == [(Place(CH), {"role": "admin"})], "главная не в личный чат или бот задвоен в данных"
    assert tg.alive(CH) == [nav.live(db, Place(CH))]


async def test_answer_stale_under_an_inaccessible_message_dims_it_and_shows_main_in_its_chat(chat, db):
    bot, tg = chat
    old = await show.send_menu_to(bot, db, Place(CH), "old", menu())
    # прямой вызов: вход такое нажатие сюда не шлёт, но функцию зовут маршрутизатор `stale` и разбор отказа
    cb = _press(bot, {"message_id": old, "date": 0, "chat": {"id": CH, "type": "private"}})
    assert isinstance(cb.message, InaccessibleMessage)
    main = Main(db)
    await stale.answer_stale(cb, main)
    calls = [(name, getattr(m, "message_id", None)) for name, m in tg.calls]
    pressed = tg.names().index("answerCallbackQuery")
    assert calls[pressed + 1] == ("editMessageReplyMarkup", old), "недоступное сообщение не погашено"
    assert main.calls == [(Place(CH), {})] and tg.alive(CH) == [nav.live(db, Place(CH))] and nav.live(db, Place(CH)) != old


async def test_stale_router_takes_only_what_nobody_else_took(chat, db):
    bot, tg = chat
    mid = await show.send_menu_to(bot, db, Place(CH), "m", menu())
    main = Main(db)
    dp, taken = dispatcher(main)
    await dp.feed_update(bot, tg.update(CH, mid, "known"), db=db)
    assert taken == ["known"] and main.calls == []
    await dp.feed_update(bot, tg.update(CH, mid, "m:legacy:1"), db=db)
    assert len(main.calls) == 1 and main.calls[0][1]["db"] is db
    assert tg.toasts[-1] == words.STALE_MENU and tg.alive(CH) == [nav.live(db, Place(CH))]


# ── «Скрыть» ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("button", [HideCB, HideKeepCB])
async def test_hide_deletes_live_menu_and_forgets_pointer(chat, db, button):
    bot, tg = chat
    mid = await show.send_menu_to(bot, db, Place(CH), "m", menu())
    main = Main(db)
    dp, _ = dispatcher(main)
    await dp.feed_update(bot, tg.update(CH, mid, button().pack()), db=db)
    assert not tg.has(CH, mid) and nav.live(db, Place(CH)) is None
    assert tg.toasts == [None] and main.calls == []


async def test_hide_of_notice_keeps_live_menu(chat, db):
    bot, tg = chat
    live = await show.send_menu_to(bot, db, Place(CH), "m", menu())
    notice = tg.post(CH, "n", menu("hd"))
    await hide.on_hide(tg.press(CH, notice, HideCB().pack()), db)
    assert not tg.has(CH, notice) and nav.live(db, Place(CH)) == live and tg.toasts == [None]


async def test_hide_refused_for_age_is_told_and_the_menu_stays(chat, db):
    bot, tg = chat
    mid = await show.send_menu_to(bot, db, Place(CH), "m", menu())
    tg.fail["deleteMessage"] = ["Bad Request: message can't be deleted"]
    await hide.on_hide(tg.press(CH, mid, HideCB().pack()), db)
    assert tg.has(CH, mid) and nav.live(db, Place(CH)) == mid and tg.toasts == [words.TOO_OLD]


async def test_routers_are_fresh_per_dispatcher(db):
    main = Main(db)
    assert hide.make_router() is not hide.make_router()
    assert stale.make_router(main) is not stale.make_router(main)

"""draft.py — приём объявления: текст, картинки альбомом; на шаге текста и прямо на проверке.

Новый текст заменяет прежний — так «не влезло, пришли заново» и правка опечатки работают сами; картинки копятся до
альбома, лишние не принимаются. Текст — `html_text`, а не голая строка: форматирование живёт в сущностях сообщения;
длина — по видимым знакам в единицах UTF-16, как считает Telegram; теги в счёт не идут. Что показать после — решает
`wizard.forward`: предел длины проверяется там, на итоговом черновике.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, show
from awgbot.bot.broadcast import memo, wizard
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db
from awgbot.bot.tg.pictures import ALBUM_MAX
from awgbot.render.broadcast import draft as words
from awgbot.render.textfmt.atoms import _u16


async def on_text(cb: CallbackQuery, state: FSMContext, db: Db, **_: Any) -> None:
    """«изменить» у «✉️ Объявление»."""
    got = await dialog.alive(state, memo.KIND)
    await state.set_state(Broadcast.text)
    await show.edit(cb, db, wizard.text_step(got))
    await cb.answer()


async def on_part(message: Message, state: FSMContext, db: Db, **data: Any) -> None:
    chat = message.chat.id
    # прежний отложенный показ — до первого ожидания: иначе он успел бы собраться, пока разбираем этот кусок
    memo.cancel_show(chat)
    async with memo.lock(chat):
        # черновик уже отправляется или закрыт: кусок ему не принадлежит — дальше по маршрутам
        got = await dialog.alive(state, memo.KIND)
        await show.keep_input(db, message)
        photos = memo.photos(got)
        piece: dict[str, Any] = {}
        if message.photo:
            if len(photos) >= ALBUM_MAX:
                piece[memo.DROPPED] = int(got.get(memo.DROPPED) or 0) + 1
            else:
                # последний размер — оригинал: Telegram отдаёт лесенку превью
                piece[memo.PHOTOS] = [*photos, message.photo[-1].file_id]
        plain = (message.text or message.caption or "").strip()
        if plain:
            piece[memo.TEXT], piece[memo.TEXT_LEN] = (message.html_text or "").strip(), _u16(plain)
        if not piece:
            await show.show_parts(message, db, wizard.text_step(got, words.EMPTY), None)
            await wizard.swept(message, db, state)
            return
        await state.update_data({**piece, memo.FRESH: False, memo.ALBUM: []})
    # после картинки — с паузой: пачка альбома доезжает не одним тиком; после текста — сразу
    if message.photo:
        memo.show_later(chat, _later(message, state, db, data))
    else:
        memo.cancel_show(chat)
        await wizard.forward(message, state, db, data)


async def _later(message: Message, state: FSMContext, db: Db, data: dict[str, Any]) -> None:
    await memo.settle()
    memo.started(message.chat.id)
    await wizard.forward(message, state, db, data)


def make_router() -> Router:
    router = Router(name="admin.broadcast.draft")
    router.callback_query(BroadcastCB.filter(F.action == "text"))(on_text)
    router.message(Broadcast.text)(on_part)
    return router


__all__ = ["make_router"]

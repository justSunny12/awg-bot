"""draft.py — «📢 Текст для профилей»: приём черновика (текст, картинки альбомом) и превью «так увидят получатели».

Новый текст заменяет прежний — так «не влезло, пришли заново» и правка опечатки работают сами; картинки копятся до
альбома, лишние не принимаются. Текст — `html_text`, а не голая строка: форматирование живёт в сущностях сообщения;
длина — по видимым знакам в единицах UTF-16, как считает Telegram; теги в счёт не идут.

Превью пересобирается на каждый присланный кусок: прежнее (альбом и блок под ним) удаляется по своим номерам из
данных диалога, новое — следом. Иначе в чате копились бы альбомы, неотличимые от разосланного, и по два живых блока
подтверждения. Приглашение и присланные куски при этом остаются — до отправки или отмены: человек видит, что уже
прислал. Всё это служебное, уборка при выходе забирает и превью. Предел
длины проверяется здесь, на итоговом черновике: картинка, добавленная после длинного текста, меняет предел задним
числом. Отказ Telegram превью (разметка, длина) — ответом вместо превью: тот же текст провалил бы и рассылку.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from aiogram import Bot, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, Message, ReplyParameters

from awgbot.bot import dialog, errors, links, media, show
from awgbot.bot.handlers.admin.broadcast import common
from awgbot.bot.keyboards.broadcast import draft as kb
from awgbot.bot.keyboards.broadcast.announcement import cancel
from awgbot.bot.place import Place
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db, content
from awgbot.bot.tg.pictures import ALBUM_MAX
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import draft as words
from awgbot.render.broadcast.announcement import Row
from awgbot.render.events import plain
from awgbot.render.textfmt.atoms import TEXT_MAX, _u16

LONG = "too long"                      # отказ Telegram по длине — своим именем, прочее — разметка


def parts(rows: Sequence[Row], port: Any, got: Mapping[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    """Приглашение прислать текст: кому и, с продлением, на сколько; пределы — за вычетом шапки продления."""
    ext = bool(got.get(common.EXT))
    days = int(got.get(common.DAYS) or 0) if ext else None
    text = words.prompt(rows, links.bot_name(port), days, notice.limit(False, ext), notice.limit(True, ext), ALBUM_MAX)
    return text, cancel()


async def on_part(message: Message, state: FSMContext, db: Db, **data: Any) -> None:
    chat = message.chat.id
    # прежнее отложенное превью — до первого ожидания: иначе оно успело бы собраться, пока разбираем этот кусок
    common.cancel_render(chat)
    async with common.lock(chat):
        # черновик уже отправляется или закрыт: кусок ему не принадлежит — дальше по маршрутам
        got = await dialog.alive(state, common.KIND)
        photos = list(got.get(common.PHOTOS) or ())
        draft: dict[str, Any] = {}
        if message.photo:
            if len(photos) >= ALBUM_MAX:
                draft[common.DROPPED] = int(got.get(common.DROPPED) or 0) + 1
            else:
                # последний размер — оригинал: Telegram отдаёт лесенку превью
                photos.append(message.photo[-1].file_id)
                draft[common.PHOTOS] = photos
        plain = (message.text or message.caption or "").strip()
        if plain:
            draft[common.TEXT], draft[common.TEXT_LEN] = (message.html_text or "").strip(), _u16(plain)
        if not draft and not message.photo:
            await show.keep_input(db, message)
            await show.ask_tracked(message, db, words.EMPTY, reply_markup=cancel())
            return
        await show.keep_input(db, message)
        await state.update_data({**draft, common.FRESH: False})
    # после картинки — с паузой: пачка альбома доезжает не одним тиком; после текста — сразу
    if message.photo:
        common.render_later(chat, _later(message, state, db, data))
    else:
        common.cancel_render(chat)
        await preview(message, state, db, data)


async def _later(message: Message, state: FSMContext, db: Db, data: dict[str, Any]) -> None:
    await common.settle()
    common.started(message.chat.id)
    try:
        await preview(message, state, db, data)
    except Exception as e:                                 # noqa: BLE001 — задача идёт мимо входа: слова говорит она
        kind = errors.kind_of(e)
        errors.note(e, kind)
        await show.ask_tracked(message, db, errors.line(kind), reply_parameters=ReplyParameters(message_id=message.message_id))


async def preview(message: Message, state: FSMContext, db: Db, data: dict[str, Any]) -> None:
    """Собрать черновик, проверить и показать; отменили или отправили, пока превью ждало пачку, — ничего."""
    bot, place = message.bot, Place.of(message)
    if bot is None:
        return
    async with common.lock(place.chat):
        got = await state.get_data()
        picked = common.picked(got)
        if not picked or await state.get_state() != Broadcast.text.state:
            return
        text, photos = str(got.get(common.TEXT) or ""), list(got.get(common.PHOTOS) or ())
        if not text and not photos:
            return
        kept: dict[str, Any] = {common.SHOWN: [], common.ALBUM: [], common.DROPPED: 0, common.FRESH: True}
        notes = [words.too_many(ALBUM_MAX)] if got.get(common.DROPPED) else []
        ext = bool(got.get(common.EXT))
        limit = notice.limit(bool(photos), ext)
        length = int(got.get(common.TEXT_LEN) or 0) if text else 0
        if length > limit:
            notes.append(words.too_long(length, limit, bool(photos)))
            await _drop_shown(bot, db, place, got)
            said = await show.ask_tracked(message, db, "\n\n".join(notes), reply_markup=cancel())
            await state.update_data({**kept, common.SHOWN: [said.message_id]})
            return
        # с продлением в блоке — та же шапка-маска, что у альбома: даты у каждого свои
        shown = notice.body(notice.HEADER_MASK, text) if ext else text
        block = await _block(data, got, picked, ext, bool(photos), shown)
        if block is None:
            await state.clear()
            await message.answer(notice.NOBODY)
            return
        # прежнее уходит, когда новое уже собрано: отказ чтения оставляет его на экране
        await _drop_shown(bot, db, place, got)
        await state.update_data(kept)
        album: list[int] = []
        try:
            if photos:
                album = [m.message_id for m in await media.album(message, db, photos, shown)]
                await state.update_data({common.ALBUM: album, common.SHOWN: album})
            if notes:
                block = notes[0] + "\n\n" + block
            if not photos and _u16(plain(block)) > TEXT_MAX:
                # текст в пределе, а вместе с шапкой превью — нет: объявление — своим сообщением над блоком, как альбом
                said = await show.ask_tracked(message, db, shown, link_preview_options=show.NO_PREVIEW)
                album = [said.message_id]
                block = "\n\n".join([*notes, await _block(data, got, picked, ext, True, shown) or ""])
            out = await show.content_out(message, db, lambda: message.answer(
                block, reply_markup=kb.preview(), link_preview_options=show.NO_PREVIEW), dim_after=True)
            await state.update_data({common.SHOWN: [*album, out.message_id]})
        except TelegramBadRequest as e:
            # отказ — ответом на черновик: тот же текст провалил бы и рассылку
            said = await show.ask_tracked(message, db, words.refused(LONG in str(e)),
                                          reply_parameters=ReplyParameters(message_id=message.message_id))
            await state.update_data({common.SHOWN: [*album, said.message_id]})


async def _drop_shown(bot: Bot, db: Db, place: Place, got: Mapping[str, Any]) -> None:
    """Прежнее превью — альбом, блок, отказ — удаляется по своим номерам; с учёта служебных оно снимается тоже,
    иначе уборка при выходе удаляла бы его второй раз."""
    ids = [int(i) for i in got.get(common.SHOWN) or ()]
    if not ids:
        return
    await show.delete_many(bot, place.chat, ids)
    await show.forget_nav_if(db, place, ids)
    for one in ids:
        await db.run(content.remove, place.chat, one)


async def _block(data: dict[str, Any], got: Mapping[str, Any], picked: list[int], ext: bool, above: bool,
                 text: str) -> str | None:
    """Блок подтверждения; `above` — объявление уже стоит выше него; адресатов нет — `None`."""
    link, clock = data["link"], data["clock"]
    recipients = await common.people(link).recipients(picked, ext)
    if not recipients:
        return None
    owners = common.chosen(await common.owners(link), picked)
    rows = common.rows(owners)
    friends = not ext and any(not r.owns for r in recipients)
    bot = links.bot_name(data.get("port"))
    if not ext:
        return words.preview(clock, rows, len(recipients), friends, bot, photos=above, text=text)
    days = int(got.get(common.DAYS) or 0)
    plan = await common.subscription(link).days_plan(picked, days)
    name = dict(rows)
    paired = [((int(e.profile), name[int(e.profile)]), e) for e in plan if int(e.profile) in name]
    return words.preview(clock, rows, len(recipients), False, bot, photos=above, text=text, days=days,
                         plan=paired)


def make_router() -> Router:
    router = Router(name="admin.broadcast.draft")
    router.message(Broadcast.text)(on_part)
    return router


__all__ = ["make_router", "parts", "preview"]

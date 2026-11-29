"""show.py — помощники показа: одно живое меню в чате, служебные сообщения, приглашения к вводу.

Живое меню — одно на чат: его номер держит хранилище (`store.nav`), при показе нового прежнее гаснет
(кнопки прочь, текст остаётся). Так старые кнопки нельзя нажать, и линейность экранов не рушится.
Служебные сообщения (ссылка, файл, инструкция, приглашение к вводу, ввод человека) запоминаются
(`store.content`) и убираются при возврате в меню, чтобы чат не копил секреты и вопросы.

Правка, которую Telegram отверг не из-за «без изменений», значит, что сообщения уже нет (свои
сообщения бот правит без срока): экран уходит новым сообщением, и если правилось живое меню, живым
становится новое — иначе следующее меню не погасило бы присланное заново.

Решений о предмете здесь нет: что показать, решают экраны; здесь только куда и как.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, LinkPreviewOptions, Message

from awgbot.bot import screens
from awgbot.bot.keyboards import common as kb
from awgbot.bot.store import Db, content, nav

# меню и экраны несут ссылки на самого бота (t.me/…): превью-вложение им не нужно никогда
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
# повторное нажатие той же кнопки: экран уже такой, второе меню под ним дублировало бы его
NOT_MODIFIED = "message is not modified"
# предел deleteMessages за один запрос
DELETE_BATCH = 100
# слово роли друга: его выход из выдачи — клавиатура раздела «Друг», общей у каркаса нет
INVITED = "invited"


def origin(cb: CallbackQuery) -> tuple[Bot, int, int]:
    """(бот, чат, сообщение) нажатия: сообщение под нажатой кнопкой."""
    msg, bot = cb.message, cb.bot
    if msg is None or bot is None:
        raise RuntimeError("callback query without a message or a bot")
    return bot, msg.chat.id, msg.message_id


def _bot(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


def _not_modified(e: TelegramBadRequest) -> bool:
    return NOT_MODIFIED in str(e)


async def dim(bot: Bot, chat: int, mid: int) -> None:
    """Погасить меню: кнопки прочь, текст остаётся. Сообщения нет или оно старое — не страшно."""
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
    except Exception:                                      # noqa: BLE001 — гашение не важнее показа
        pass


async def dim_previous(bot: Bot, db: Db, chat: int, keep: int | None = None) -> None:
    """Погасить живое меню чата перед показом нового; keep — сообщение, которое вызывающий уже
    превратил в след: гасить его повторно — гарантированный «без изменений»."""
    prev = await db.run(nav.live, chat)
    if prev is None or prev == keep:
        return
    await dim(bot, chat, prev)


async def edit(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Правка сообщения под нажатой кнопкой; «без изменений» — молча, иная отвергнутая — новым
    сообщением (а было живым меню — живым становится новое)."""
    bot, chat, mid = origin(cb)
    try:
        await bot.edit_message_text(text=text, chat_id=chat, message_id=mid, reply_markup=markup,
                                    link_preview_options=NO_PREVIEW)
    except TelegramBadRequest as e:
        if _not_modified(e):
            return
        sent = await bot.send_message(chat, text, reply_markup=markup, link_preview_options=NO_PREVIEW)
        if await db.run(nav.live, chat) == mid:
            await db.run(nav.touch, chat, sent.message_id)


async def edit_nav(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None) -> None:
    """Переход по кнопке: сообщение под ней правится и становится живым меню; прежнее живое,
    если это было другое сообщение, гаснет."""
    bot, chat, mid = origin(cb)
    # прежнее живое, новое живое и история — одной транзакцией хранилища
    prev = await db.run(nav.touch, chat, mid)
    if prev is not None and prev != mid:
        await dim(bot, chat, prev)
    await edit(cb, db, text, markup)


async def send_menu_to(bot: Bot, db: Db, chat: int, text: str, markup: InlineKeyboardMarkup | None) -> int:
    """Меню новым сообщением без входящего сообщения — по событию (старт процесса, уведомление);
    прежнее живое гаснет. Номер нового сообщения."""
    await dim_previous(bot, db, chat)
    sent = await bot.send_message(chat, text, reply_markup=markup, link_preview_options=NO_PREVIEW)
    await db.run(nav.touch, chat, sent.message_id)
    return sent.message_id


async def send_menu(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup | None,
                    keep: int | None = None) -> None:
    """Меню новым сообщением в чат входящего, прежнее живое гаснет — единая точка показа, держит
    «одно живое меню в чате». keep — как у `dim_previous`."""
    bot, chat = _bot(message), message.chat.id
    await dim_previous(bot, db, chat, keep=keep)
    sent = await bot.send_message(chat, text, reply_markup=markup, link_preview_options=NO_PREVIEW)
    await db.run(nav.touch, chat, sent.message_id)


async def delete_many(bot: Bot, chat: int, ids: Iterable[int]) -> None:
    """Удалить сообщения пачками по 100 одним запросом; пачку роняет один недоступный номер —
    тогда поштучно (каждое на один запрос дольше — 30 меню по одному шли до 10 секунд)."""
    todo = [int(i) for i in ids if i]
    for i in range(0, len(todo), DELETE_BATCH):
        chunk = todo[i:i + DELETE_BATCH]
        try:
            await bot.delete_messages(chat_id=chat, message_ids=chunk)
            continue
        except Exception:                                  # noqa: BLE001 — поштучно ниже
            pass
        for mid in chunk:
            try:
                await bot.delete_message(chat_id=chat, message_id=mid)
            except Exception:                              # noqa: BLE001 — старше 48 ч или уже удалено
                pass


async def purge_menus(bot: Bot, db: Db, chat: int) -> None:
    """Убрать все прошлые меню чата — повторный /start, «начать заново»: стопка прежних панелей
    (пусть и без кнопок) над новой заставляла бы листать историю ради одного живого экрана. Что
    Telegram удалить не даст (старше 48 ч), молча остаётся — оно и так мёртвое."""
    ids = await db.run(nav.pop_history, chat)
    # живое меню, ставшее живым мимо истории (завершитель под выдачей и экран на его месте), — тоже
    # меню: без него оно пережило бы /start с кнопками, а следующее меню его уже не погасит
    live = await db.run(nav.live, chat)
    if live is not None and live not in ids:
        ids.append(live)
    await delete_many(bot, chat, ids)
    await db.run(nav.set_live, chat, None)


async def _track(db: Db, sent: Message | None) -> None:
    if sent is not None:
        await db.run(content.add, sent.chat.id, sent.message_id)


async def ask_here(cb: CallbackQuery, db: Db, state: FSMContext, prompt: str, kind: str,
                   ref: int = 0, **data: Any) -> None:
    """Приглашение к вводу на месте экрана с «Отмена». В память диалога кладётся экран-контекст
    (kind, ref): после ввода или отмены он рисуется заново (`back_to_context`). Само приглашение —
    служебное: убирается вместе с вводом человека."""
    _, chat, mid = origin(cb)
    await state.update_data(ctx_kind=kind, ctx_ref=int(ref or 0), **data)
    await edit(cb, db, prompt, kb.cancel_input(kind, ref))
    await db.run(content.add, chat, mid)


async def back_to_context(message: Message, db: Db, data: Mapping[str, Any], *, note: str = "",
                          state: FSMContext | None = None, **ctx: Any) -> None:
    """После ввода: убрать приглашение и ввод, показать экран-контекст новым сообщением с итогом
    первой строкой. Экрана нет (объект пропал, старый диалог) — главная роли; нет и её — ничего."""
    chat = message.chat.id
    await cleanup_content(_bot(message), db, chat)
    parts = await screens.render(str(data.get("ctx_kind") or "main"), int(data.get("ctx_ref") or 0),
                                 chat_id=chat, note=note, state=state, **ctx)
    if parts is None:
        parts = await screens.render("main", chat_id=chat, note=note, **ctx)
    if parts is None:
        return
    await send_menu(message, db, *parts)


async def show_screen(message: Message, db: Db, kind: str, ref: int = 0, *, new: bool = False,
                      **ctx: Any) -> bool:
    """Экран реестра по ссылке /start <параметр>: команда убирается из чата (она служебная — и
    когда экрана нет), экран — на месте живого меню, как переход по кнопке. new — ссылка из
    уведомления: живое меню может быть далеко выше, экран сразу новым сообщением внизу.
    False — такого экрана нет (чужой объект): вызывающий покажет главную."""
    chat = message.chat.id
    await forget_secret(message)
    parts = await screens.render(kind, ref, chat_id=chat, **ctx)
    if parts is None:
        return False
    text, markup = parts
    await show_parts(message, db, text, markup, new=new)
    return True


async def show_parts(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup | None, *,
                     new: bool = False) -> None:
    """Готовый экран на месте живого меню или, с new, новым сообщением."""
    bot, chat = _bot(message), message.chat.id
    live = None if new else await db.run(nav.live, chat)
    if live is not None:
        try:
            await bot.edit_message_text(text=text, chat_id=chat, message_id=live, reply_markup=markup,
                                        link_preview_options=NO_PREVIEW)
            edited = True
        except TelegramBadRequest as e:
            # «без изменений» — экран уже такой (две ссылки за секунду): второе меню не нужно
            edited = _not_modified(e)
        except Exception:                                  # noqa: BLE001 — сообщение старое или удалено
            edited = False
        if edited:
            # приглашение к вводу было служебным, теперь это экран — уборка его не снесёт; запись —
            # вне попытки правки: её сбой не повод слать второе меню поверх правленого
            await db.run(content.remove, chat, live)
            return
    await send_menu(message, db, text, markup)


async def ask_tracked(message: Message, db: Db, text: str, **kw: Any) -> Message:
    """Промежуточное служебное сообщение (вопрос диалога, переспрос) — запоминается, при возврате
    в меню его сотрёт `cleanup_content`. Итог действия так не шлётся: он остаётся следом."""
    sent = await message.answer(text, **kw)
    await _track(db, sent)
    return sent


async def cleanup_content(bot: Bot, db: Db, chat: int, keep: int | None = None) -> None:
    """Удалить выданные служебные сообщения — при возврате в меню. keep — сообщение под нажатой
    кнопкой: оно станет экраном, а не улетит (его учёт снимается тоже). Удалённое живое меню
    забывается — иначе следующий показ правил бы то, чего в чате нет."""
    ids = [i for i in await db.run(content.pop, chat) if i != keep]
    await delete_many(bot, chat, ids)
    await forget_nav_if(db, chat, ids)


async def forget_nav_if(db: Db, chat: int, deleted: int | Iterable[int]) -> None:
    """Живое меню среди удалённых — указатель прочь."""
    gone = {int(deleted)} if isinstance(deleted, int) else {int(i) for i in deleted}
    live = await db.run(nav.live, chat)
    if live is not None and live in gone:
        await db.run(nav.set_live, chat, None)


async def content_finisher(message: Message, db: Db, text: str, role: str,
                           markup: InlineKeyboardMarkup | None = None) -> None:
    """Завершитель под выданным содержимым: что выше и что делать, и выход. Становится живым меню
    (прежнее гаснет) и сам — служебным: убирается при возврате вместе с содержимым. Выход по
    умолчанию — «в меню» роли; у друга выход свой (раздел «Друг»), поэтому markup обязателен."""
    if markup is None:
        if role == INVITED:
            raise ValueError("invited: finisher markup is required")
        markup = kb.to_menu()
    bot, chat = _bot(message), message.chat.id
    await dim_previous(bot, db, chat)
    sent = await message.answer(text, reply_markup=markup)
    # живым — без истории меню: завершитель уходит уборкой служебных, а не повторным /start
    await db.run(nav.set_live, chat, sent.message_id)
    await _track(db, sent)


async def forget_secret(message: Message) -> None:
    """Убрать из чата присланное человеком: содержимое уже в памяти, а в истории Telegram оно
    осталось бы навсегда (токен, пароль, ключ, файл копии). Не удалось — молча."""
    try:
        await _bot(message).delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except Exception:                                      # noqa: BLE001 — старше 48 ч или уже удалено
        pass


async def drop_message(cb: CallbackQuery, db: Db | None = None) -> None:
    """Удалить сообщение под кнопкой (перед выдачей содержимого: прежнее меню не должно висеть над
    ним); удалить нельзя — хотя бы погасить. С db — удалённое живое меню забывается."""
    bot, chat, mid = origin(cb)
    try:
        await bot.delete_message(chat_id=chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — гасим ниже
        await dim(bot, chat, mid)
        return
    if db is not None:
        await forget_nav_if(db, chat, mid)


__all__ = ["NO_PREVIEW", "ask_here", "ask_tracked", "back_to_context", "cleanup_content", "content_finisher",
           "delete_many", "dim", "dim_previous", "drop_message", "edit", "edit_nav", "forget_nav_if",
           "forget_secret", "origin", "purge_menus", "send_menu", "send_menu_to", "show_parts", "show_screen"]

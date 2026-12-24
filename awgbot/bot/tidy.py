"""tidy.py — уборка чата: удаление пачками, служебные сообщения при возврате в меню, все прошлые меню при `/start`,
присланное человеком секретное.

Живое меню среди удалённого забывается — иначе следующий показ правил бы то, чего в чате нет; неудалённое живое
гаснет (`drop`). Что показать вместо убранного, решает показ (`show`).
"""
from __future__ import annotations

from collections.abc import Iterable

from aiogram import Bot
from aiogram.types import Message

from awgbot.bot.lists.msgs.retire import drop
from awgbot.bot.place import Place
from awgbot.bot.store import Db, nav, shown

# предел deleteMessages за один запрос
DELETE_BATCH = 100


def _bot(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


async def delete_many(bot: Bot, chat: int, ids: Iterable[int]) -> list[int]:
    """Удалить сообщения пачками по 100 одним запросом; пачку роняет один недоступный номер —
    тогда поштучно (каждое на один запрос дольше — 30 меню по одному шли до 10 секунд). Ответ — номера,
    которые не удалились: поштучный путь знает это точно, а принятая пачка считается удалённой целиком —
    неудаляемые номера (старше 48 ч) Telegram в ней пропускает молча. Поэтому сообщение, судьба которого
    важна (живое меню), удаляется отдельным запросом (`drop`)."""
    todo = [int(i) for i in ids if i]
    left: list[int] = []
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
                left.append(mid)
    return left


async def purge_menus(bot: Bot, db: Db, place: Place) -> None:
    """Убрать все прошлые меню чата — повторный /start, «начать заново»: стопка прежних панелей
    (пусть и без кнопок) над новой заставляла бы листать историю ради одного живого экрана. Уходит
    и живое меню, ставшее живым мимо истории (завершитель, экран на его месте): иначе с новым меню
    в чате остались бы два сообщения с кнопками. Прошлое меню, которое Telegram удалить не даст (старше
    48 ч), молча остаётся — оно и так погашено; такое живое меню гаснет (`drop`). История и живое меню читаются
    одним заходом, указатель снимается, когда живое меню ушло из чата."""
    ids, live = await db.run(nav.purge, place)
    await delete_many(bot, place.chat, [i for i in ids if i != live])
    if live is not None:
        await drop(bot, db, place.chat, live)
        await db.run(nav.set_live, place, None)


async def cleanup_content(bot: Bot, db: Db, place: Place, keep: int | None = None) -> list[int]:
    """Удалить выданные служебные сообщения — при возврате в меню. keep — сообщение под нажатой
    кнопкой: оно станет экраном, а не улетит (его учёт снимается тоже). Удалённое живое меню
    забывается — иначе следующий показ правил бы то, чего в чате нет; неудалённое — гаснет до того, как
    забыто (`drop`): потом его уже никто не погасит. Ответ — номера, бывшие на учёте, с keep: был ли он
    служебным, знает только учёт. Учёт и живое меню читаются одним заходом; живое меню не среди убранного — больше
    в базу не ходим."""
    held, live = await db.run(shown.take_held, place)
    ids = [i for i in held if i != keep]
    await delete_many(bot, place.chat, [i for i in ids if i != live])
    if live is not None and live in ids:
        await drop(bot, db, place.chat, live)
        await forget_nav_if(db, place, ids)
    return held


async def forget_nav_if(db: Db, place: Place, deleted: int | Iterable[int]) -> None:
    """Живое меню среди удалённых — указатель прочь; одним заходом, а не среди удалённых — без записи."""
    await db.run(nav.forget, place, (int(deleted),) if isinstance(deleted, int) else tuple(int(i) for i in deleted))


async def forget_secret(message: Message) -> None:
    """Убрать из чата присланное человеком: содержимое уже в памяти, а в истории Telegram оно
    осталось бы навсегда (токен, пароль, ключ, файл копии). Не удалось — молча."""
    try:
        await _bot(message).delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except Exception:                                      # noqa: BLE001 — старше 48 ч или уже удалено
        pass


__all__ = ["DELETE_BATCH", "cleanup_content", "delete_many", "forget_nav_if", "forget_secret", "purge_menus"]

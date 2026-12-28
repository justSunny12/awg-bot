"""tidy.py — уборка чата: удаление пачками, служебные сообщения при возврате в меню, все прошлые меню и служебные при
`/start`, присланное человеком секретное.

Живое меню среди удалённого забывается — иначе следующий показ правил бы то, чего в чате нет; неудалённое живое
гаснет (`drop`). Что показать вместо убранного, решает показ (`show`).
"""
from __future__ import annotations

from collections.abc import Iterable

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import Message

from awgbot.bot.lists.msgs.retire import drop
from awgbot.bot.place import Place, bot_of
from awgbot.bot.store import Db, content, nav, shown

# предел deleteMessages за один запрос
DELETE_BATCH = 100


async def delete_many(bot: Bot, chat: int, ids: Iterable[int]) -> list[int]:
    """Удалить сообщения пачками по 100 одним запросом; пачку роняет один недоступный номер —
    тогда поштучно (каждое на один запрос дольше — 30 меню по одному шли до 10 секунд). Ответ — номера,
    которые не удалились по сети или паузе Telegram, — их есть смысл удалять ещё раз (старое, уже удалённое и чат,
    закрытый для бота, не в счёт): поштучный путь знает это точно, а принятая пачка считается удалённой целиком —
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
            except (TelegramBadRequest, TelegramForbiddenError):
                pass                                       # старше 48 ч, уже удалено или чат закрыт: повтор не поможет
            except Exception:                              # noqa: BLE001 — сеть: сообщение ещё в чате
                left.append(mid)
    return left


async def take_away(bot: Bot, db: Db, place: Place, ids: Iterable[int]) -> None:
    """Снятое с учёта — из чата; не удалилось по сети — снова на учёт (`content.put_back`)."""
    left = await delete_many(bot, place.chat, ids)
    if left:
        await db.run(content.put_back, place, left)


async def start_over(bot: Bot, db: Db, place: Place) -> None:
    """Убрать все прошлые меню чата, за ними служебные — повторный /start, «начать заново»: стопка прежних панелей
    (пусть и без кнопок) над новой заставляла бы листать историю ради одного живого экрана. Уходит
    и живое меню, ставшее живым мимо истории (завершитель, экран на его месте): иначе с новым меню
    в чате остались бы два сообщения с кнопками. Прошлое меню, которое Telegram удалить не даст (старше
    48 ч), молча остаётся — оно и так погашено; такое живое меню гаснет (`drop`). История и живое меню читаются
    одним заходом; указатель снимается, когда живое меню ушло из чата, — вместе с учётом служебных, до их удаления: сбой
    посреди удаления меню оставляет служебные на учёте, и ключ среди них убирает следующая уборка."""
    ids, live = await db.run(nav.purge, place)
    await delete_many(bot, place.chat, [i for i in ids if i != live])
    if live is not None:
        await drop(bot, db, place.chat, live)
    held, live = await db.run(shown.take_held, place, left=live is not None)
    await _take_away(bot, db, place, held, live)


async def _take_away(bot: Bot, db: Db, place: Place, ids: list[int], live: int | None) -> None:
    """Служебные `ids`, снятые с учёта, — из чата; живое меню `live` среди них — отдельным запросом, и забыто."""
    await take_away(bot, db, place, [i for i in ids if i != live])
    if live is not None and live in ids:
        await drop(bot, db, place.chat, live)
        await forget_nav_if(db, place, *ids)


async def cleanup_content(bot: Bot, db: Db, place: Place, keep: int | None = None) -> list[int]:
    """Удалить выданные служебные сообщения — при возврате в меню. keep — сообщение под нажатой
    кнопкой: оно станет экраном, а не улетит (его учёт снимается тоже). Удалённое живое меню
    забывается — иначе следующий показ правил бы то, чего в чате нет; неудалённое — гаснет до того, как
    забыто (`drop`): потом его уже никто не погасит. Ответ — номера, бывшие на учёте, с keep: был ли он
    служебным, знает только учёт. Учёт и живое меню читаются одним заходом; живое меню не среди убранного — больше
    в базу не ходим."""
    held, live = await db.run(shown.take_held, place)
    await _take_away(bot, db, place, [i for i in held if i != keep], live)
    return held


async def forget_nav_if(db: Db, place: Place, *deleted: int) -> None:
    """Живое меню среди удалённых — указатель прочь; одним заходом, а не среди удалённых — без записи."""
    await db.run(nav.forget, place, deleted)


async def forget_secret(message: Message) -> None:
    """Убрать из чата присланное человеком: содержимое уже в памяти, а в истории Telegram оно
    осталось бы навсегда (токен, пароль, ключ, файл копии). Не удалось — молча."""
    try:
        await bot_of(message).delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except Exception:                                      # noqa: BLE001 — старше 48 ч или уже удалено
        pass


__all__ = ["DELETE_BATCH", "cleanup_content", "delete_many", "forget_nav_if", "forget_secret", "start_over", "take_away"]

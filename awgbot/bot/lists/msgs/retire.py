"""retire.py — часть пакета lists/msgs: прежнее меню уходит из чата.

Ниже пришло новое меню — прежнее удаляется: второго места в чате не бывает, а итогов, ради которых его стоило бы
хранить, в нём нет. Telegram не дал (старше 48 часов) — остаётся текст без кнопок: клавиатура снята, а у богатого
сообщения и слова-кнопки в самом тексте становятся простым текстом (`rich.mute`; тело — из записи учёта).
Уведомлений это не касается: у них снимаются кнопки исполненного действия (`show.dim`), двери в тексте живут.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aiogram.exceptions import TelegramBadRequest

from awgbot.bot.store import Db, msgs
from awgbot.bot.tg import rich as tg_rich
from awgbot.render.textfmt import rich

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger(__name__)

# отказ удаления: сообщения в чате уже нет, гасить нечего
GONE = "message to delete not found"


async def _text(db: Db, chat: int, mid: int) -> str:
    """Тело богатого сообщения по записи; записи нет или это не оно — пусто."""
    try:
        rec = await db.run(msgs.get, chat, mid)
    except Exception as e:                                       # noqa: BLE001 — гашение важнее учёта
        log.warning("lists: запись сообщения %d чата %d не прочитана (%s)", mid, chat, type(e).__name__)
        return ""
    return rec.html if rec is not None and not rec.cap and rich.is_page(rec.html) else ""


async def mute(bot: Bot, db: Db, chat: int, mid: int) -> None:
    """Меню остаётся в чате текстом без кнопок — и под ним, и в нём самом. Сообщения нет или оно старое — не страшно."""
    html = await _text(db, chat, mid)
    try:
        if html:
            await tg_rich.edit(bot, chat, mid, rich.mute(html), None)
            return
    except Exception as e:                                       # noqa: BLE001 — снимем хотя бы клавиатуру
        log.info("lists: меню %d чата %d без кнопок в тексте не правится (%s)", mid, chat, type(e).__name__)
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
    except Exception:                                            # noqa: BLE001 — гашение не важнее показа
        pass


async def drop(bot: Bot, db: Db, chat: int, mid: int) -> None:
    """Убрать меню отдельным запросом (пачка удаления промолчала бы, что его не удалила); удалить нельзя — погасить:
    иначе рядом с новым меню в чате остались бы два сообщения с кнопками."""
    try:
        await bot.delete_message(chat_id=chat, message_id=mid)
    except TelegramBadRequest as e:
        if GONE not in str(e):
            await mute(bot, db, chat, mid)
    except Exception:                                            # noqa: BLE001 — сеть: гасим, что сможем
        await mute(bot, db, chat, mid)


__all__ = ["GONE", "drop", "mute"]

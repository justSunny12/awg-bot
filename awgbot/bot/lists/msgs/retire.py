"""retire.py — часть пакета lists/msgs: прежнее меню гаснет.

Ниже пришло новое меню. У прежнего первой строкой стоял итог (его положил в запись показ) — оно правится до
одного итога и одной кнопки «Скрыть» и дальше живёт обычным следом: ссылки итога — с меткой «-n» (нажатая из
следа, она открыла бы экран новым сообщением внизу, а не перерисовала живое меню ниже), «Скрыть» — до такта.
Меню, у которого «Скрыть» не дожила бы до такта (после 48 часов Telegram не удаляет сообщение бота), — итог без
кнопок. Меню без итога гаснет, как прежде: кнопки прочь, текст остаётся. Правка не удалась — итог записи снят
(меню уже не станет следом), кнопки прочь, как прежде. Меню с подписью (фото, файл) правится как подпись.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import LinkPreviewOptions

from awgbot.bot import links
from awgbot.bot.keyboards import common as kb
from awgbot.bot.store import Db, expiry, msgs

from . import zone

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger(__name__)

_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_SAME = "message is not modified"


async def _drop_note(db: Db, chat: int, mid: int, now: datetime) -> None:
    try:
        await db.run(msgs.drop_note, chat, mid, now=now)
    except Exception as e:                                       # noqa: BLE001 — гашение важнее учёта
        log.warning("lists: итог записи сообщения %d чата %d не снят (%s)", mid, chat, type(e).__name__)


async def _trace(bot: Bot, db: Db, rec: msgs.Msg, now: datetime) -> bool:
    """Меню с итогом — следом из итога; ложь — правка не вышла."""
    chat, mid = rec.chat, rec.mid
    try:
        hopeless = expiry.hide_hopeless(rec.sent, now=now, tz=await zone(db))
        markup = None if hopeless else kb.hide_only()
        text = links.mark_new(rec.note)
        if rec.cap:
            await bot.edit_message_caption(chat_id=chat, message_id=mid, caption=text, reply_markup=markup)
        else:
            await bot.edit_message_text(text=text, chat_id=chat, message_id=mid, reply_markup=markup,
                                        link_preview_options=_NO_PREVIEW)
    except TelegramBadRequest as e:
        if _SAME not in (e.message or "").lower():
            return False                                         # «без изменений» — след уже такой
    except Exception:                                            # noqa: BLE001 — как прежде: снять кнопки
        return False
    log.info("lists: сообщение %d чата %d — меню с итогом оставлено следом", mid, chat)
    return True


async def retire(bot: Bot, db: Db, chat: int, mid: int, *, now: datetime) -> None:
    """Погасить прежнее живое меню `mid`: с итогом — следом, без итога — снять кнопки."""
    chat, mid = int(chat), int(mid)
    rec = None
    try:
        rec = await db.run(msgs.get, chat, mid)
    except Exception as e:                                       # noqa: BLE001 — гашение важнее учёта
        log.warning("lists: запись сообщения %d чата %d не прочитана (%s)", mid, chat, type(e).__name__)
    if rec is not None and rec.note:
        traced = await _trace(bot, db, rec, now)
        # итог — только у живого меню: след его уже не несёт как итог, и следующее меню не погасит след снова
        # (посредник снимает его тоже, но гашение не полагается на то, что посредник стоит на сессии)
        await _drop_note(db, chat, mid, now)
        if traced:
            return
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
    except Exception:                                            # noqa: BLE001 — удалено или старое: не страшно
        pass


__all__ = ["retire"]

"""hide.py — часть пакета lists/msgs: нажатая «Скрыть».

Сообщение удалено — его снимки и запись прочь без отметки, тем же действием: это обязательство обработчика
(`bot/handlers/hide.py`), не надежда на посредник. Посредник видит удаление тоже — повтор безвреден, снятие
идемпотентно.
"""
from __future__ import annotations

import logging

from awgbot.bot.store import Db, msgs

log = logging.getLogger(__name__)


async def on_hidden(db: Db, chat: int, mid: int) -> list[str]:
    """Снимки и запись сообщения прочь; ответ — снятые ключи."""
    chat, mid = int(chat), int(mid)
    try:
        keys = await db.run(msgs.forget, chat, mid, True)
    except Exception as e:                                       # noqa: BLE001 — сообщение уже удалено
        log.warning("lists: запись сообщения %d чата %d не снята (%s)", mid, chat, type(e).__name__)
        return []
    if keys:
        log.info("lists: сообщение %d чата %d удалено — снимки %s сняты", mid, chat, keys)
    return keys


__all__ = ["on_hidden"]

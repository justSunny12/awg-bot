"""hide.py — часть пакета lists/msgs: сообщение ушло по «Скрыть» — нажатой или вышедшей по сроку.

Сообщение удалено — его снимки и запись прочь без отметки, тем же действием; было живым меню — указатель прочь,
иначе следующий показ правил бы пустоту. Это обязательство удалившего (`bot/handlers/hide.py`, такт — `heal`), не
надежда на посредник. Посредник видит удаление тоже — повтор безвреден, снятие
идемпотентно.
"""
from __future__ import annotations

import logging

from awgbot.bot.store import Db, msgs, nav

log = logging.getLogger(__name__)


async def on_hidden(db: Db, chat: int, mid: int) -> list[str]:
    """Снимки, запись и указатель меню сообщения прочь; ответ — снятые ключи."""
    chat, mid = int(chat), int(mid)
    try:
        keys = await db.run(msgs.forget, chat, mid, True)
        await db.run(nav.drop_live, chat, mid)
    except Exception as e:                                       # noqa: BLE001 — сообщение уже удалено
        log.warning("lists: запись сообщения %d чата %d не снята (%s)", mid, chat, type(e).__name__)
        return []
    if keys:
        log.info("lists: сообщение %d чата %d удалено — снимки %s сняты", mid, chat, keys)
    return keys


__all__ = ["on_hidden"]

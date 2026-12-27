"""issued.py — ночная уборка выданного: ключ (ссылка, QR, файл) или код приглашения, под которым человек больше ничего не
нажал.

Обычно выданное уходит со следующим же экраном (`show.sweep_keys`). Экрана не было — сообщение осталось бы в истории
чата навсегда: через 48 часов Telegram не даёт боту его удалить. Поэтому такт после полуночи удаляет всё, что к
полуночи провисело не меньше `HANG_S`; выданное позже ждёт следующей ночи — человек мог зазеваться. Пришедшее уведомление —
не действие человека и выданного не трогает. Догон на старте бота идёт и днём, но мерит от той же полуночи: перезапуск
среди дня не уносит ключ, который человек сейчас копирует.

Ушло само живое меню (ссылка, QR или файл с «🏠 Главная», код профиля) — ниже приходит главная без звука: чат не остаётся
без кнопок. Есть другое меню (шаг гайда под ключом) — главной нет.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Final

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from awgbot.bot import show
from awgbot.bot.agent import acting
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content, nav
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import refusals

log = logging.getLogger(__name__)

# главная роли без звука новым меню на место: её даёт сборка процесса
Main = Callable[[Bot, Place], Awaitable[None]]

HANG_S: Final = 3600                # с — столько выданное висит к полуночи, прежде чем ночь вправе его убрать


def until(now: datetime, tz: tzinfo) -> datetime:
    """Выданное не позже этого момента проход убирает: `HANG_S` до последней полуночи пояса показа."""
    midnight = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc) - timedelta(seconds=HANG_S)


async def _main(bot: Bot, main: Main, chat: int) -> None:
    try:
        with acting(f"telegram:{chat}"):
            await main(bot, Place(chat))
    except Exception as e:                                       # noqa: BLE001 — выданное убрано; меню даст `/start`
        log.warning("выданное: главная в чат %d не ушла (%s)", chat, type(e).__name__)


async def sweep(bot: Bot, db: Db, main: Main, *, now: datetime, tz: tzinfo) -> int:
    """Убрать выданное, а чату, оставшемуся без живого меню, — главную; ответ — сколько отложено до повтора (сеть, пауза Telegram): оно остаётся на учёте."""
    done = later = 0
    bare: list[int] = []                                         # чаты, где ушло живое меню
    pace = tg_pace.of(bot)
    for chat, mid in await db.run(content.issued, int(until(now, tz).timestamp())):
        await pace.turn(chat)
        shut = False                                             # чат закрыт для бота: слать туда нечего
        try:
            await bot.delete_message(chat_id=chat, message_id=mid)
        except TelegramBadRequest as e:
            if refusals.DELETE_GONE not in str(e):
                # старше 48 часов (бот столько не работал): кнопок у выданного не остаётся, сказать некому — журнал
                log.warning("выданное: сообщение %d чата %d Telegram не удалил (%s)", mid, chat, type(e).__name__)
                await show.dim(bot, chat, mid)
        except TelegramForbiddenError:
            shut = True
            log.info("выданное: чат %d закрыт для бота — сообщение %d снято с учёта", chat, mid)
        except Exception as e:                                   # noqa: BLE001 — повтор такта или следующая ночь
            log.info("выданное: сообщение %d чата %d не удалено (%s) — отложено", mid, chat, type(e).__name__)
            later += 1
            continue
        await db.run(content.remove, chat, mid)
        if await db.run(nav.live, Place(chat)) == mid:
            await db.run(nav.drop_live, chat, mid)
            if not shut:
                bare.append(chat)
        done += 1
    for chat in bare:
        await _main(bot, main, chat)
    log.info("выданное: такт — убрано %d, отложено %d", done, later)
    return later


__all__ = ["HANG_S", "Main", "sweep", "until"]

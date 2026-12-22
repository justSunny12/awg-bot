"""msgs — учёт и правка сообщений бота со ссылками на снимки, кнопкой «Скрыть» и итогом живого меню (часть пакета
`lists`; записи и снимки — `bot/store/msgs`, `bot/store/snaps`).

Единая точка — посредник запросов сессии бота (`watch`): видит каждую отправку, правку и удаление, после удачного
ответа Telegram ведёт запись сообщения (чат, номер, момент отправки, клавиатура, ключи снимков, отправленный HTML).
Правит сообщения `heal`: ссылка умершего снимка — текстом (вытесненный — тем же действием, до ответа обработчику;
истёкший — тактом после полуночи), «Скрыть» старше суток — прочь: у администратора кнопка, у остальных — сообщение.

Итог первой строкой живого меню посредник не угадывает по тексту: его кладёт в запись показ, который итог и
приклеил, после ответа Telegram. Правка текста посредником итог записи снимает — новый текст его уже не несёт,
а несущий итог показ положит его заново.

Части: `scan` — чистые разборы HTML и клавиатуры; `watch` — посредник; `heal` — правка и проход такта.
"""
from __future__ import annotations

import contextvars
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone, tzinfo
from typing import TYPE_CHECKING, Any

from awgbot.bot.store import Db, meta
from awgbot.common.clock import show_zone

if TYPE_CHECKING:
    from aiogram import Bot

# правка идёт от heal: запись он обновляет сам, посредник её не трогает (иначе снял бы итог записи)
OWN: contextvars.ContextVar[bool] = contextvars.ContextVar("lists_msgs_own", default=False)

# фоновая задача процесса (повтор правки после 429): ставит её тот, кто снимает задачи на остановке
Spawn = Callable[[Coroutine[Any, Any, None]], object]
Now = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def zone(db: Db) -> tzinfo:
    """Пояс показа по последнему известному имени: от него считается, доживёт ли «Скрыть» до такта. Имени нет
    или не разобрать — UTC, как у входа бота."""
    name = await db.run(meta.zone)
    return show_zone(name, timezone.utc) if name else timezone.utc


def attach(bot: Bot, db: Db, *, spawn: Spawn, now: Now = utc_now) -> None:
    """Повесить посредник учёта на сессию бота; `spawn` — куда ставить фоновые повторы правок, `now` — часы
    записей."""
    from .watch import Watch
    bot.session.middleware(Watch(db, spawn=spawn, now=now))


__all__ = ["OWN", "Now", "Spawn", "attach", "utc_now", "zone"]

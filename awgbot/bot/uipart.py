"""uipart.py — часть интерфейса из копии: дескрипторы порта и приём ждущей части после привета.

Часть ждёт у агента файлом, когда копию восстановили, а бота на связи не было. Бот берёт её на каждом привете:
`ui_pending` → `ui_take` → приём своей базой (`store/part.py`) → `ui_taken` с исходом, и агент убирает файл. Агент
не ответил на любом шаге — строка журнала; файл у агента остаётся, пока бот не назвал исход, и следующий привет
повторит; отказ своей базы при приёме — тоже (строка журнала, исход не называется). Повтор приёма той же части
безвреден: база её узнаёт по отпечатку. Номера своего бота нет (токен не по форме) — части не берутся: агент держит
её файлом. Всё — от имени цикла бота: часть — служебное, не показ человеку.
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from typing import Final

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import UiLoaded
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.store import Db, DbError, part
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.bot.uipart")

# тот же предел, что у агента, который держит часть файлом: больше он сам не принял бы
PART_MAX: Final = 64 * 1024 * 1024


def read(fd: int, limit: int = PART_MAX) -> bytes:
    """Содержимое дескриптора — своим дублем (чужой дескриптор не закрывается), с начала файла; больше
    `limit` — `limit{why: size}`."""
    with os.fdopen(os.dup(fd), "rb") as f:
        try:
            f.seek(0)
        except OSError:
            pass                                         # канал, а не файл: читаем с текущего места
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ApiError("limit", {"why": "size", "max": limit})
    return data


def fd_of(data: bytes) -> Fd:
    """Дескриптор безымянного файла с содержимым, с начала: файла на диске нет, закрыл последний — пропал."""
    with tempfile.TemporaryFile() as tmp:
        tmp.write(data)
        tmp.flush()
        tmp.seek(0)
        return Fd(os.dup(tmp.fileno()))


def _take(fd: int) -> bytes | None:
    try:
        return read(fd, PART_MAX)
    except ApiError:
        return None
    finally:
        os.close(fd)


async def pull(link: Link, db: Db, bot: int | None) -> UiLoaded | None:
    """Взять ждущую часть, если есть; `bot` — номер своего бота из токена. Ответ — исход приёма, `None` — части нет,
    номера нет или агент не ответил. Часть сверх предела — не нашего вида (`format`): иначе она возвращалась бы на
    каждом привете. Отказ базы — исключение дальше, `ui_taken` не зовётся: часть ждёт следующего привета."""
    if bot is None:
        return None
    tg = link.of(telegram_api.Api, "channels.telegram")
    with acting(SELF):
        try:
            got = await tg.ui_pending()
            if got is None:
                return None
            data = await asyncio.to_thread(_take, await tg.ui_take(got.print))
            try:
                loaded = UiLoaded(why="format") if data is None else await db.run(part.load, data, bot)
            except DbError as e:
                log.error("часть интерфейса из копии не принята: база отказала (%s) — повтор на следующем соединении",
                          type(e).__name__)
                raise
            await tg.ui_taken(got.print, loaded)
        except RemoteError as e:
            log.warning("часть интерфейса из копии не взята: агент ответил %s — повтор на следующем соединении",
                        e.name)
            return None
    return loaded


__all__ = ["PART_MAX", "fd_of", "pull", "read"]

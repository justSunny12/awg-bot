"""copies.py — файлы резервной копии в чат: одни правила у копии по событию и у копии по кнопке.

Файлы открываются по именам из ответа о копии (`backups.open`) по одному, от имени того, кто действует сейчас
(событие — от имени адресата, кнопка — от имени нажавшего): дескриптор — ответ вызова целиком. Файла нет (`failed`) —
`None`: показать нечего; прочий отказ — наверх. Открытые на пути отказа закрываются здесь: наверх уходят только все
разом.

Файлы уходят документами по одному, подпись — у каждого (`tg.documents`). Видимый текст подписи длиннее предела
Telegram — запасная строка: резать разметку нельзя. Telegram не разобрал разметку подписи — те же файлы с запасной
строкой. Содержимое читается в память до отправки: запрос того же файла повторяется (пауза 429, следующий круг).
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import os
import re
from collections.abc import Iterable, Sequence
from typing import Final

from aiogram import Bot
from aiogram.types import BufferedInputFile

from awgbot.agent.backups import api as backups_api
from awgbot.bot.agent import Link
from awgbot.bot.place import Place
from awgbot.bot.tg import send as tg
from awgbot.bot.tg.pace import Pace
from awgbot.bot.tg.send import Sent
from awgbot.proto.errors import RemoteError
from awgbot.render import backup as words

log = logging.getLogger("awgbot.bot.copies")

_TAGS: Final = re.compile(r"<[^>]*>")


def close(fds: Iterable[int]) -> None:
    for fd in fds:
        with contextlib.suppress(OSError):
            os.close(fd)


async def opened(link: Link, names: Sequence[str]) -> tuple[int, ...] | None:
    """Файлы копии по именам; какого-то нет — `None`, уже открытые закрыты: часть файлов не показывается."""
    backups = link.of(backups_api.Api, "backups")
    out: list[int] = []
    kept = False
    try:
        for name in names:
            try:
                out.append(int(await backups.open(name)))
            except RemoteError as e:
                if e.name != "failed":
                    raise
                log.info("копия: файл не открылся (%s)", e.data.get("why", ""))
                return None
        kept = True
        return tuple(out)
    finally:
        if not kept:
            close(out)


def caption(text: str, spare: str, name: str) -> str:
    """Подпись файлов; видимый текст длиннее предела Telegram — запасная строка `spare`. `name` — для журнала."""
    if len(html.unescape(_TAGS.sub("", text))) <= words.CAPTION_MAX:
        return text
    log.warning("копия: подпись %s длиннее предела — запасная строка", name)
    return spare


def _load(fd: int) -> bytes:
    with os.fdopen(os.dup(fd), "rb") as f:
        with contextlib.suppress(OSError):
            f.seek(0)
        return f.read()


async def send(bot: Bot, place: Place, files: Sequence[tuple[int, str]], text: str, spare: str, *, name: str,
               silent: bool, pace: Pace) -> Sent:
    """Файлы (дескриптор, имя) с подписью `text`; дескрипторы закрывает вызывающий."""
    given = [BufferedInputFile(await asyncio.to_thread(_load, fd), filename=n) for fd, n in files]
    sent = await tg.documents(bot, place, given, caption(text, spare, name), silent=silent, pace=pace)
    if sent.outcome == "markup":
        log.warning("копия: %s — Telegram не разобрал разметку подписи, запасная строка", name)
        sent = await tg.documents(bot, place, given, spare, silent=silent, pace=pace)
    return sent


__all__ = ["caption", "close", "opened", "send"]

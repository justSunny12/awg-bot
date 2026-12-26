"""ongoing.py — долгое действие по нажатию: ход и итог — своим сообщением под меню.

Копия, подъём интерфейса, начало и завершение переезда идут дольше, чем живёт ответ на нажатие, а итог их длиннее
всплывашки. Поэтому: слой вопроса закрывается сразу (меню — снова экран-хозяин, им можно пользоваться), под меню
приходит сообщение хода без кнопок, и в него же правится итог или отказ, со «Скрыть». Не правится — итог приходит
новым сообщением, с повторами: действие исполнено, и промолчать о нём нельзя. Итог без слов (`None`) — сообщение хода
уходит: всё сказано иначе (файлом копии).

После итога хозяин перечитывается на своём месте — если человек за это время ничего не нажал и не написал: иначе он
лёг бы на экран, который тот уже открыл.

Сообщение хода не служебное: уборка чата при переходах его не трогает. От второго нажатия защищает вызывающий — кнопка
с действием берёт свой диалог (`dialog.claim`) до вызова.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, TypeVar

from aiogram.types import CallbackQuery

from awgbot.bot import errors, outcome, screens, show, tidy
from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.proto.errors import RemoteError

log = logging.getLogger("awgbot.bot.ongoing")

T = TypeVar("T")


async def _calm(step: Awaitable[Any]) -> None:
    """Шаг показа вокруг действия: сбой — строкой журнала, само действие и его итог важнее вида."""
    try:
        await step
    except Exception as e:                                 # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("долгое действие: шаг показа не удался (%s)", type(e).__name__)


async def run(cb: CallbackQuery, db: Db, host: tuple[str, int], data: Mapping[str, Any], *, going: str,
              act: Callable[[], Awaitable[T]], said: Callable[[T], Awaitable[str | None]],
              refused: Callable[[RemoteError], str | None], **extra: Any) -> T | None:
    """`going` — слова хода, `act` — действие агента, `said` — итог словами по его ответу, `refused` — отказ словами
    раздела целиком (`None` — своих нет: общие слова отказа). `host` — экран под меню, `data` — данные обновления как
    есть, `extra` — что вызывающий называет сам. Ответ — ответ действия; отказано — `None`."""
    bot, place, _ = show.origin(cb)
    await _calm(outcome.done_here(cb, db, host, data, **extra))
    pace = tg_pace.of(bot)
    note = await tg.send(bot, place, going, None, silent=False, pace=pace)
    got: T | None = None
    text: str | None
    try:
        got = await act()
    except RemoteError as e:
        kind = errors.kind_of(e)
        text = refused(e)
        if text is None or kind != "internal":
            errors.note(e, kind)
        text = text or errors.line(kind)
    else:
        text = await said(got)
    if text is None:
        if note.message is not None:
            await _calm(tidy.delete_many(bot, place.chat, [note.message]))
    elif note.message is None or not (await tg.edit(bot, place.chat, note.message, text, hide_only(), pace=pace)).done:
        await tg.persist(bot, place, text, hide_only(), pace=pace)
    if answers.latest(cb):
        await _calm(_again(cb, db, host, data, extra))
    return got


async def _again(cb: CallbackQuery, db: Db, host: tuple[str, int], data: Mapping[str, Any], extra: Mapping[str, Any]) -> None:
    _, place, _ = show.origin(cb)
    parts = await screens.render(host[0], host[1], data, place=place, db=db, **extra)
    if parts is not None and answers.latest(cb):           # чтение хозяина тоже ждёт: человек мог уйти за это время
        await show.edit(cb, db, *parts)


__all__ = ["run"]

"""outcome.py — экран после удавшегося действия.

Действие удалось — дальше одно правило у всех разделов: экран-цель перечитан и показан, затем исход
(`show.tell`: всплывашкой, а когда ответ на нажатие уже взят сторожем входа, — подсветкой нового значения на цели);
кнопок исполненного действия на экране не остаётся. Цель не собралась — главная роли; не собралась и она — исход
всплывашкой. «Не собрался» — и «экрана нет» (объект пропал, список пуст), и отказ чтения: отказ — строкой журнала,
входу не поднимается — исход человеку уже сказан, а слова входа «не выполнено» были бы неправдой. Между действием и
показом обработчик сам агента не читает: слова исхода — из ответа действия и прочитанного до него, экран собирает
цель.
Формы: «на месте» (`done_here`) — цель на месте нажатого; «новым» (`done_anew`, нажатие не из живого меню, кнопка
уведомления) — цель новым меню ниже, уведомление остаётся без кнопок исполненного действия, следа-итога нет. После
ввода — `back_to_context` (та же цепочка). Не собрались ни цель, ни главная — у формы «на месте» нажатое остаётся
следом без кнопок со словами исхода (`trace`): иначе человеку осталась бы одна всплывашка.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aiogram.types import CallbackQuery, InlineKeyboardButton

from awgbot.bot import screens, show
from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.keyboards.common import kept
from awgbot.bot.place import Place
from awgbot.bot.store import Db, nav
from awgbot.bot.tg import answers

log = logging.getLogger(__name__)

# цель: сборщик (`None` — экрана нет) или вид реестра с параметром
Target = Callable[[], Awaitable[screens.Parts | None]] | tuple[str, int]
_STAYS = frozenset({HideCB.__prefix__, HideKeepCB.__prefix__})


async def _target(target: Target, data: Mapping[str, Any], place: Place, extra: dict[str, Any]) -> screens.Parts | None:
    """Экран-цель; не собрался — `None`."""
    if isinstance(target, tuple):
        return await screens.render(target[0], target[1], data, place=place, **extra)
    try:
        return await target()
    except Exception as e:                                 # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("экран после действия в чате %d не собрался: %s", place.chat, type(e).__name__)
        return None


async def _main(data: Mapping[str, Any], place: Place, extra: dict[str, Any]) -> screens.Parts | None:
    return await screens.render("main", 0, data, place=place, **extra)


async def _resolved(target: Target, data: Mapping[str, Any], place: Place, mark: str,
                    extra: dict[str, Any]) -> tuple[screens.Parts | None, str]:
    """(экран, строка подсветки): цель, а не собралась она — главная, и подсвечивать на ней нечего. Нет и главной —
    `None`."""
    parts = await _target(target, data, place, extra)
    return (parts, mark) if parts is not None else (await _main(data, place, extra), "")


async def done_here(cb: CallbackQuery, db: Db, target: Target, data: Mapping[str, Any], *, toast: str = "",
                    alert: bool = False, mark: str = "", fail: str = "", trace: str = "", **extra: Any) -> None:
    """Действие удалось, форма «на месте»: цель (или главная) на месте нажатого, затем исход — всплывашка `toast`
    (пусто — пустой ответ) или подсветка значения строки `mark` цели; `fail` — удалось не всё: отказ на той же цели
    (`show.tell`). Не собралось ничего — след `trace` (слова всплывашки, HTML) без кнопок, без него нажатое гаснет.
    `data` — данные обновления как есть, `extra` — что вызывающий называет сам."""
    bot, place, mid = show.origin(cb)
    parts, mark = await _resolved(target, data, place, mark, dict(extra, db=db))
    if parts is not None:
        await show.tell(cb, db, parts, toast=toast, alert=alert, mark=mark, fail=fail)
        return
    if trace:
        await show.edit(cb, db, trace, None)
    else:
        await show.mute(bot, db, place.chat, mid)
    await answers.outcome(cb, toast, alert=alert, fail=fail)


def _stays(button: InlineKeyboardButton) -> bool:
    """Кнопка уведомления, которую исполненное действие не трогает: «Скрыть» и ссылки."""
    return bool(button.url) or (button.callback_data or "").split(":", 1)[0] in _STAYS


async def spent(cb: CallbackQuery) -> None:
    """У нажатого уведомления — только «Скрыть» и двери: действие его кнопок исполнено."""
    bot, place, mid = show.origin(cb)
    await show.dim(bot, place.chat, mid, kept(getattr(cb.message, "reply_markup", None), _stays))


async def done_anew(cb: CallbackQuery, db: Db, target: Target, data: Mapping[str, Any], *, toast: str = "",
                    alert: bool = False, mark: str = "", **extra: Any) -> None:
    """Действие удалось, форма «новым»: цель (или главная) новым меню ниже, затем исход (`done_here`). Нажатое
    уведомление остаётся с «Скрыть» и дверями, кнопки исполненного действия снимаются; нажатое живое меню уходит,
    как при любом новом меню. Не собралось ничего — исход всплывашкой, живое меню гаснет."""
    bot, place, mid = show.origin(cb)
    note = await db.run(nav.live, place) != mid
    parts, mark = await _resolved(target, data, place, mark, dict(extra, db=db))
    if parts is not None:
        await show.tell(cb, db, parts, toast=toast, alert=alert, mark=mark, new=True)
    else:
        if not note:
            await show.mute(bot, db, place.chat, mid)
        await answers.outcome(cb, toast, alert=alert)
    if note:
        await spent(cb)


__all__ = ["Target", "done_anew", "done_here", "spent"]

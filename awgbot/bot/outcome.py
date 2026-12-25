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
ввода — `back_to_context` (та же цепочка). У экрана прежнего вида (тело без блоков) итог ещё и первой строкой
(`note`), а не собралась цель — следом без кнопок (`trace`); итог, понятный на цели по ней самой (имя объекта в
шапке), на главной и в следе называет объект сам (`away`): там его не видно.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.bot import screens, show
from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.place import Place
from awgbot.bot.store import Db, nav
from awgbot.render.textfmt.atoms import toast_cap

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


async def done_here(cb: CallbackQuery, db: Db, target: Target, data: Mapping[str, Any], *, toast: str = "",
                    alert: bool = False, mark: str = "", fail: str = "", note: str = "", away: str = "", trace: str = "",
                    **extra: Any) -> None:
    """Действие удалось, форма «на месте»: цель (или главная) на месте нажатого, затем исход — всплывашка `toast`
    (пусто — пустой ответ) или подсветка значения строки `mark` цели; `fail` — удалось не всё: отказ на той же цели
    (`show.tell`). Прежний вид: итог на цели — `note`; цель не
    собралась — `away` (пусто — `note`); не собралось ничего — итог строкой остаётся следом без кнопок, без итога
    строкой — след `trace` (слова всплывашки, HTML), без него нажатое гаснет. `data` — данные обновления как есть,
    `extra` — что вызывающий называет сам."""
    bot, place, mid = show.origin(cb)
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra)
    if parts is None:
        note, mark = away or note, ""
        parts = await _main(data, place, extra)
    if parts is not None:
        await show.tell(cb, db, parts, toast=toast, alert=alert, mark=mark, fail=fail, note=note)
        return
    if note or trace:
        await show.edit(cb, db, note or trace, None)
    else:
        await show.mute(bot, db, place.chat, mid)
    await cb.answer(toast_cap(fail) if fail else toast or None, show_alert=alert or bool(fail))


def _stays(markup: InlineKeyboardMarkup | None) -> InlineKeyboardMarkup | None:
    """Кнопки уведомления, которые исполненное действие не трогает: «Скрыть» и ссылки."""
    rows = [[b for b in row if b.url or (b.callback_data or "").split(":", 1)[0] in _STAYS]
            for row in (markup.inline_keyboard if markup is not None else [])]
    rows = [r for r in rows if r]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def done_anew(cb: CallbackQuery, db: Db, target: Target, data: Mapping[str, Any], *, toast: str = "",
                    alert: bool = False, mark: str = "", **extra: Any) -> None:
    """Действие удалось, форма «новым»: цель (или главная) новым меню ниже, затем исход (`done_here`). Нажатое
    уведомление остаётся с «Скрыть» и дверями, кнопки исполненного действия снимаются; нажатое живое меню уходит,
    как при любом новом меню. Не собралось ничего — исход всплывашкой, живое меню гаснет."""
    bot, place, mid = show.origin(cb)
    note = await db.run(nav.live, place) != mid
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra)
    if parts is None:
        mark = ""
        parts = await _main(data, place, extra)
    if parts is not None:
        await show.tell(cb, db, parts, toast=toast, alert=alert, mark=mark, new=True)
    else:
        if not note:
            await show.mute(bot, db, place.chat, mid)
        await cb.answer(toast or None, show_alert=alert)
    if note:
        await show.dim(bot, place.chat, mid, _stays(getattr(cb.message, "reply_markup", None)))


__all__ = ["Target", "done_anew", "done_here"]

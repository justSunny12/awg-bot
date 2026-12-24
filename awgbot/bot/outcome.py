"""outcome.py — экран после удавшегося действия.

Действие удалось — дальше одно правило у всех разделов: исход говорится всегда, кнопок исполненного действия на
экране не остаётся; затем — экран-цель; не собрался — главная роли; не собралась и она — остаётся сказанный исход.
«Не собрался» — и «экрана нет» (объект пропал, список пуст), и отказ чтения: отказ — строкой журнала, входу не
поднимается — исход человеку уже сказан, а слова входа «не выполнено» были бы неправдой. Между действием и показом
обработчик сам агента не читает: слова исхода — из ответа действия и прочитанного до него, экран собирает цель.
Формы — по экрану, как в 4.2.0: «на месте» (`done_here`) — цель на месте нажатого, затем всплывашка исхода; при
полном отказе на месте нажатого остаётся след без кнопок — итог строкой, а у исхода только всплывашкой — её же
слова: всплывашка гаснет за секунды, и в чате осталось бы прежнее состояние; «след и новым» (`done_anew`) —
всплывашка исхода, нажатое — след итога без кнопок, цель новым сообщением ниже. После ввода — `back_to_context`
(та же цепочка). Итог, который на экране-цели понятен по нему самому (имя объекта в шапке), на главной и в следе
называет объект сам (`away`): там его не видно.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aiogram.types import CallbackQuery

from awgbot.bot import screens, show
from awgbot.bot.place import Place
from awgbot.bot.store import Db

log = logging.getLogger(__name__)

# цель: сборщик (`None` — экрана нет) или вид реестра с параметром
Target = Callable[[], Awaitable[screens.Parts | None]] | tuple[str, int]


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
                    alert: bool = False, note: str = "", away: str = "", trace: str = "", **extra: Any) -> None:
    """Действие удалось, форма «на месте»: цель (или главная) на месте нажатого с итогом первой строкой, затем
    всплывашка `toast` (пусто — пустой ответ). Итог на цели — `note`; цель не собралась — `away` (пусто — `note`).
    Не собралось ничего — итог строкой остаётся следом без кнопок; без итога строкой — след `trace` (слова
    всплывашки, HTML), без него нажатое гаснет. `data` — данные обновления как есть, `extra` — что вызывающий
    называет сам."""
    bot, place, mid = show.origin(cb)
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra)
    if parts is None:
        note = away or note
        parts = await _main(data, place, extra)
    if parts is not None:
        await show.edit(cb, db, *parts, note=note)
    elif note or trace:
        await show.edit(cb, db, note or trace, None)
    else:
        await show.mute(bot, db, place.chat, mid)
    await cb.answer(toast or None, show_alert=alert)


async def done_anew(cb: CallbackQuery, db: Db, trace: str, target: Target, data: Mapping[str, Any], *,
                    toast: str = "", alert: bool = False, **extra: Any) -> None:
    """Действие удалось, форма «след и новым»: всплывашка `toast`, нажатое — след `trace` без кнопок, цель (или
    главная) новым сообщением ниже; не собралось ничего — остаётся след."""
    await cb.answer(toast or None, show_alert=alert)
    await show.edit(cb, db, trace, None)
    bot, place, mid = show.origin(cb)
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra) or await _main(data, place, extra)
    if parts is not None:
        # след уже без кнопок — второй раз не гасить
        await show.send_menu_to(bot, db, place, *parts, keep=mid)


__all__ = ["Target", "done_anew", "done_here"]

"""paging.py — листание длинных списков: кнопок и страниц текста.

Правило одно на весь интерфейс: не больше десяти рядов кнопок на экране. Списки кнопок, которые в десятку не
влезают, режутся на страницы (`keyboards.common.page_slice`; экраны собирают ряды списка и листания через
`ui.paged`). Тем же механизмом листаются страницы текста — экраны-списки (`lists.page.paged` и
`keyboards.common.page_row`) и экран «весь список». Таблица богатого экрана — `cut` и ряд `keyboards.common.turns`
под ней. Страницу помнит этот модуль — по месту показа, имени списка и его
параметру, в памяти процесса. Не в данных диалога намеренно: почти каждый обработчик начинает с их очистки, и
страница сбрасывалась бы на каждом действии в списке.

Кнопка листания несёт `PageCB`: имя списка, страницу и упакованный колбэк, который рисует экран. Обработчик
запоминает страницу и скармливает диспетчеру тот же колбэк заново — экран перерисовывается своим обработчиком,
с той страницы; вход проходит это обновление второй раз (права — из его кэша). Перезапуск бота теряет
страницы: список откроется с первой.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final, TypeVar

from aiogram import Bot, Dispatcher, Router
from aiogram.types import CallbackQuery, Update

from awgbot.bot.callbacks import PageCB
from awgbot.bot.place import Place

T = TypeVar("T")

ROWS: Final = 10                        # строк таблицы богатого экрана на странице
WHOLE: Final = 12                       # столько строк — ещё без страниц
LAST: Final = 1 << 20                   # последняя страница, сколько бы их ни было: лишнее `cut` зажмёт

_pages: dict[tuple[Place | None, str, int], int] = {}


def page_of(place: Place | None, screen: str, ref: int = 0) -> int:
    return _pages.get((place, screen, int(ref or 0)), 0)


def remember(place: Place | None, screen: str, ref: int, page: int) -> None:
    _pages[(place, screen, int(ref or 0))] = max(0, int(page))


def forget(place: Place | None, screen: str, ref: int = 0) -> None:
    """Список снова с первой страницы — записью не обзаводясь: ссылка `/start` несёт ref из ввода человека, и
    память на каждый из них не растёт."""
    _pages.pop((place, screen, int(ref or 0)), None)


def cut(rows: Sequence[T], page: int, whole: int = WHOLE) -> tuple[Sequence[T], int, int]:
    """(строки страницы таблицы, её номер после зажима, всего страниц): список мог сократиться между нажатиями.
    `whole` — сколько строк экран вмещает без страниц: у того, где под таблицей есть ещё блоки, — меньше."""
    total = 1 if len(rows) <= whole else -(-len(rows) // ROWS)
    cur = min(max(page, 0), total - 1)
    return (rows if total == 1 else rows[cur * ROWS:(cur + 1) * ROWS]), cur, total


async def turn_page(cb: CallbackQuery, callback_data: PageCB, dispatcher: Dispatcher, bot: Bot,
                    event_update: Update) -> None:
    place = Place.of(cb.message) if cb.message is not None else None
    # страница запоминается до перерисовки: иначе стрелка «листала» бы с опозданием на одно нажатие
    remember(place, callback_data.screen, callback_data.ref, callback_data.page)
    if not callback_data.back:
        await cb.answer()
        return
    # тот же экран, тем же обработчиком, с новой страницы: подменяем данные колбэка и отдаём диспетчеру как
    # новое событие
    again = cb.model_copy(update={"data": callback_data.back})
    await dispatcher.feed_update(bot, Update(update_id=event_update.update_id, callback_query=again))
    try:
        await cb.answer()
    except Exception:                                     # noqa: BLE001
        pass                                              # обработчик экрана уже ответил


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер (обе роли листают): один и тот же в два не включить."""
    router = Router(name="paging")
    router.callback_query(PageCB.filter())(turn_page)
    return router


__all__ = ["LAST", "ROWS", "WHOLE", "cut", "forget", "make_router", "page_of", "remember", "turn_page"]

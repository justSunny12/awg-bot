"""ui.py — кнопки и ряды клавиатур, общие у экранов.

Клавиатура пишется рядами как есть (`rows`): ряд — список кнопок, кнопка — `(подпись, данные[,
"danger"])` или готовая кнопка `btn` (ссылка, копирование); хвосты `back` и `to_menu`, сетка
`grid`. `InlineKeyboardBuilder` в коде экранов не используется: раскладку видно в одном выражении.

Кнопки в тексте богатого экрана — `word` (слово в строке) и `row` (ряд): те же подписи и данные, но частью тела.

Подписи — из `render.chat`, атомы текста экрана — из `render.textfmt` (обработчики берут их прямо,
отсюда они не переэкспортируются).
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Sequence, TypeVar

from aiogram.filters.callback_data import CallbackData
from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.render import bar, chat
from awgbot.render.textfmt import rich

# данные кнопки: упакованная строка или объект данных кнопки
Cb = str | CallbackData
# кнопка в раскладке: (подпись, данные) / (подпись, данные, "danger") / готовая кнопка
Button = tuple[str, Cb] | tuple[str, Cb, str] | InlineKeyboardButton
Row = Button | Sequence[Button | None] | None

T = TypeVar("T")


def btn(text: str, cb: Cb | None = None, *, danger: bool = False, url: str | None = None,
        copy: str | None = None) -> InlineKeyboardButton:
    """Кнопка: данные (строка или объект данных кнопки), ссылка (url) или копирование текста
    (copy); danger — красная (Bot API 9.x, старые клиенты рисуют обычную)."""
    # поля, которых у кнопки нет, не передаются вовсе: разметка уходит в Telegram без пустых ключей
    kw: dict[str, Any] = {}
    if url is not None:
        kw["url"] = url
    elif copy is not None:
        kw["copy_text"] = CopyTextButton(text=copy)
    elif isinstance(cb, str):
        kw["callback_data"] = cb
    elif cb is not None:
        kw["callback_data"] = cb.pack()
    else:
        raise ValueError(f"{text!r}: no callback, url or copy")
    if danger:
        kw["style"] = "danger"
    return InlineKeyboardButton(text=text, **kw)


def _button(b: Button) -> InlineKeyboardButton:
    if isinstance(b, InlineKeyboardButton):
        return b
    text, cb, *flags = b
    if set(flags) - {"danger"}:
        # ссылка и копирование — через btn: в кортеже флагом их не выразить
        raise ValueError(f"{text!r}: {flags}")
    return btn(text, cb, danger="danger" in flags)


def rows(*spec: Row) -> InlineKeyboardMarkup:
    """Ряды кнопок как есть. Ряд — список кнопок; одиночная кнопка (кортеж или готовая кнопка) —
    свой ряд. None вместо кнопки или ряда — пропуск, пустой ряд выпадает: условные кнопки пишутся
    прямо в раскладке."""
    out: list[list[InlineKeyboardButton]] = []
    for row in spec:
        if row is None:
            continue
        items: Sequence[Button | None] = [row] if isinstance(row, (tuple, InlineKeyboardButton)) else row
        buttons = [_button(b) for b in items if b is not None]
        if buttons:
            out.append(buttons)
    return InlineKeyboardMarkup(inline_keyboard=out)


def word(text: str, cb: Cb) -> str:
    """Слово-кнопка в тексте богатого экрана."""
    return rich.word(text, cb if isinstance(cb, str) else cb.pack())


def row(*buttons: tuple[str, Cb] | tuple[str, Cb, rich.Style] | None) -> str:
    """Ряд кнопок в тексте богатого экрана; стиль — третьим (`danger`, `primary`), None — пропуск. Кнопок нет — ряда
    нет."""
    out = []
    for b in buttons:
        if b is not None:
            text, cb, *style = b
            out.append(rich.button(text, cb if isinstance(cb, str) else cb.pack(), *style))
    return rich.row(*out)


def grid(buttons: Sequence[T | None], per: int) -> list[list[T]]:
    """Плоский список кнопок — рядами по per (None пропускаются)."""
    present = [b for b in buttons if b is not None]
    return [present[i:i + per] for i in range(0, len(present), per)]


def back(cb: Cb, text: str = chat.BACK) -> tuple[str, Cb]:
    """Хвост «назад» — на экран cb."""
    return (text, cb)


def to_menu(cb: Cb, text: str = chat.TO_MENU) -> tuple[str, Cb]:
    """Хвост «в меню» — на главную роли cb."""
    return (text, cb)


def home(cb: Cb) -> tuple[str, Cb]:
    """Выход сообщения без панели — на главную роли cb."""
    return (bar.EXIT, cb)


def paged(items: Iterable[T], page: int | None, *, static: int, screen: str, ref: int, back: str,
          button: Callable[[int, T], Button]) -> list[list[Button]]:
    """Ряды списка с листанием: по кнопке на запись (button(index, item) — index по ПОЛНОМУ списку) и ряд
    листания, если страницы есть. static — сколько постоянных рядов у экрана кроме списка (правило десяти рядов
    — `keyboards.common.page_slice`)."""
    # ленивый импорт: клавиатуры каркаса сами строятся на этом модуле
    from awgbot.bot.keyboards.common import page_nav, page_slice
    chunk, cur, prev, nxt = page_slice(items, page, static)
    out: list[list[Button]] = [[button(i, item)] for i, item in chunk]
    nav: list[Button] = list(page_nav(screen, ref, cur, prev, nxt, back))
    if nav:
        out.append(nav)
    return out


__all__ = ["Cb", "Button", "Row", "back", "btn", "grid", "home", "paged", "row", "rows", "to_menu", "word"]

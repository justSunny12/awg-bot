"""Клавиатуры каркаса: убрать клавиатуру у поля ввода, подтверждение, «в меню» под содержимым, «скрыть» у уведомлений (`append_hide_row` дописывает её к
готовой разметке), ряды листания длинных списков."""
from __future__ import annotations

import hashlib
from typing import Callable, Iterable, TypeVar

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove

from awgbot.bot import ui
from awgbot.bot.callbacks import HideCB, HideKeepCB, Menu, PageCB
from awgbot.render import chat

T = TypeVar("T")


def reply_hide() -> ReplyKeyboardRemove:
    """Убрать клавиатуру у поля ввода (когда открыто главное меню)."""
    return ReplyKeyboardRemove()


def confirm(cancel_cb: ui.Cb, do_text: str, do_cb: ui.Cb, *, danger: bool = True) -> InlineKeyboardMarkup:
    """Подтверждение: отмена первой, действие второй; разрушительное — красным (style у кнопки,
    Bot API 9.x; старые клиенты рисуют обычную)."""
    do: ui.Button = (do_text, do_cb, "danger") if danger else (do_text, do_cb)
    return ui.rows([(chat.CONFIRM_CANCEL, cancel_cb), do])


def notify_toggle(on: bool, cb: ui.Cb) -> tuple[str, ui.Cb]:
    """Тумблер «уведомить пользователя» на экранах правки условий администратором (лимиты, период, продление,
    блокировка, снятие паузы): нажатие переключает и перерисовывает экран."""
    return (chat.NOTIFY_ON if on else chat.NOTIFY_OFF, cb)


def to_menu() -> InlineKeyboardMarkup:
    """Одна кнопка «в меню» — завершитель под содержимым."""
    return ui.rows(ui.to_menu(Menu(action="main")))


def append_hide_row(markup: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
    """Дописывает «скрыть» ПОСЛЕДНЕЙ строкой к готовой разметке: так у уведомления со своими
    кнопками действия остаётся способ убрать его из чата."""
    return ui.rows(*markup.inline_keyboard, (chat.HIDE, HideCB()))


def hide_only() -> InlineKeyboardMarkup:
    """Клавиатура из одной кнопки «скрыть» — у уведомлений без своих кнопок действия."""
    return ui.rows((chat.HIDE, HideCB()))


def hide_kept() -> InlineKeyboardMarkup:
    """То же у сообщения, которое остаётся человеку, когда кнопка отживёт: объявление администратора."""
    return ui.rows((chat.HIDE, HideKeepCB()))


def kept(markup: InlineKeyboardMarkup | None, stays: Callable[[InlineKeyboardButton], bool]) -> InlineKeyboardMarkup | None:
    """Клавиатура сообщения только с кнопками, у которых `stays`; пустые ряды уходят, не осталось ни одной кнопки —
    клавиатуры нет."""
    rows = [[b for b in row if stays(b)] for row in (markup.inline_keyboard if markup is not None else [])]
    rows = [r for r in rows if r]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


# ── листание длинных списков ────────────────────────────────────────────────
# Правило одно на весь интерфейс: не больше десяти РЯДОВ кнопок на экране. Кнопки списка (по одной в ряду)
# занимают то, что осталось от постоянных рядов экрана; не влезло — страницы, и тогда ряд листания (две кнопки)
# тоже входит в десятку. Экраны собирают список кнопок через `ui.paged`; страницы текста («весь список»,
# `lists.page`) — тот же ряд листания через `page_nav`, страницу помнит `paging`.
MAX_ROWS = 10


def entry_tag(text: object) -> str:
    """Короткая метка записи списка для колбэка: сам текст в 64 байта не влезает, а номер один сменит хозяина,
    стоит списку измениться (двойное нажатие, правка из другого места между показом и нажатием)."""
    return hashlib.sha1(str(text).encode()).hexdigest()[:8]


def entry_key(n: int, entry: object) -> str:
    """Данные кнопки записи списка: «<номер>.<метка>» — номер по полному списку, метка от самой записи."""
    return f"{n}.{entry_tag(entry)}"


def entry_at(val: str) -> tuple[int, str]:
    """Номер и метка из данных `entry_key`; не по форме — номер -1: такой записи нет ни в каком списке."""
    at, _, tag = val.partition(".")
    return (int(at) if at.isdigit() else -1), tag


def page_slice(items: Iterable[T], page: int | None, static: int) -> tuple[list[tuple[int, T]], int, bool, bool]:
    """(кнопки этой страницы, страница после зажима, есть ли назад, есть ли вперёд). static — сколько постоянных
    РЯДОВ на экране, кроме списка и листания. Помещается целиком — страницы нет. Элементы — (index, item): номер
    в ПОЛНОМ списке остаётся у колбэков удаления и переключения."""
    seq = list(items)
    room = max(1, MAX_ROWS - static)
    if len(seq) <= room:
        return list(enumerate(seq)), 0, False, False
    per = max(1, room - 1)                      # ряд листания
    pages = (len(seq) + per - 1) // per
    cur = min(max(int(page or 0), 0), pages - 1)
    start = cur * per
    chunk = [(start + i, x) for i, x in enumerate(seq[start:start + per])]
    return chunk, cur, cur > 0, cur < pages - 1


def page_nav(screen: str, ref: int, page: int, has_prev: bool, has_next: bool,
             back: str) -> list[InlineKeyboardButton]:
    """Ряд листания: кнопки к соседним страницам (пустой — страниц нет)."""
    out = []
    if has_prev:
        out.append(ui.btn(chat.PREV_PAGE, PageCB(screen=screen, ref=ref, page=page - 1, back=back)))
    if has_next:
        out.append(ui.btn(chat.NEXT_PAGE, PageCB(screen=screen, ref=ref, page=page + 1, back=back)))
    return out


def turns(screen: str, ref: int, cur: int, total: int, back: ui.Cb, *also: tuple[str, ui.Cb]) -> str:
    """Ряд листания в тексте богатого экрана, под таблицей (`paging.cut`): по кругу; страница одна — листания нет.
    `also` — кнопки того же ряда после листания: экрану, которому строка дорога, ряд действий не нужен отдельно."""
    packed = back if isinstance(back, str) else back.pack()
    pages = () if total < 2 else tuple((label, PageCB(screen=screen, ref=ref, page=(cur + by) % total, back=packed))
                                       for label, by in ((chat.PREV, -1), (chat.NEXT, 1)))
    return ui.row(*pages, *also)


__all__ = ["reply_hide", "confirm", "notify_toggle", "to_menu","append_hide_row", "hide_kept", "hide_only", "kept", "MAX_ROWS",
           "entry_at", "entry_key", "entry_tag", "page_slice", "page_nav", "turns"]

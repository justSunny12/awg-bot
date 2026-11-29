"""Клавиатуры каркаса: убрать клавиатуру у поля ввода, отмена под приглашением к вводу,
подтверждение, «в меню» под содержимым, «скрыть» у уведомлений (`append_hide_row` дописывает её к
готовой разметке)."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardRemove

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, HideCB, Menu
from awgbot.render import chat


def reply_hide() -> ReplyKeyboardRemove:
    """Убрать клавиатуру у поля ввода (когда открыто главное меню)."""
    return ReplyKeyboardRemove()


def cancel_input(kind: str, ref: int = 0) -> InlineKeyboardMarkup:
    """Отмена под приглашением к вводу — возврат на экран (kind, ref) реестра экранов без
    сообщения-следа."""
    return ui.rows((chat.CANCEL, CancelCB(kind=kind, ref=ref)))


def confirm(cancel_cb: ui.Cb, do_text: str, do_cb: ui.Cb, *, danger: bool = True) -> InlineKeyboardMarkup:
    """Подтверждение: отмена первой, действие второй; разрушительное — красным (style у кнопки,
    Bot API 9.x; старые клиенты рисуют обычную)."""
    do: ui.Button = (do_text, do_cb, "danger") if danger else (do_text, do_cb)
    return ui.rows([(chat.CONFIRM_CANCEL, cancel_cb), do])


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


__all__ = ["reply_hide", "cancel_input", "confirm", "to_menu", "append_hide_row", "hide_only"]

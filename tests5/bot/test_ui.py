"""Кнопки, ряды и клавиатуры каркаса.

Свойства, на которые опираются экраны: кортеж — кнопка с данными, красная — флагом, ссылка и
копирование — только через `btn`; `None` и пустые ряды выпадают; подтверждение — отмена первой;
«скрыть» дописывается последним рядом и не трогает чужие ряды.

Цена ошибки: разрушительное действие оказывается первой кнопкой под пальцем; у уведомления пропадает
способ его убрать; условная кнопка оставляет пустой ряд.
"""
from __future__ import annotations

import pytest
from aiogram.types import InlineKeyboardButton, ReplyKeyboardRemove

from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, HideCB, Menu
from awgbot.render import chat


def test_button_forms():
    assert ui.btn("a", "m:main").callback_data == "m:main"
    assert ui.btn("a", Menu(action="main")).callback_data == Menu(action="main").pack()
    link = ui.btn("a", url="https://example.org/x")
    assert link.url == "https://example.org/x" and link.callback_data is None
    copy = ui.btn("a", copy="DUMMY")
    assert copy.copy_text is not None and copy.copy_text.text == "DUMMY" and copy.callback_data is None
    assert ui.btn("a", "x", danger=True).style == "danger"
    assert ui.btn("a", "x").style is None


def test_button_leaves_absent_fields_unset():
    """Пустые поля не передаются: в разметке, уходящей в Telegram, нет лишних ключей."""
    assert ui.btn("a", "x").model_fields_set == {"text", "callback_data"}
    assert ui.btn("a", "x", danger=True).model_fields_set == {"text", "callback_data", "style"}


def test_button_without_target_is_refused():
    with pytest.raises(ValueError):
        ui.btn("a")


def test_tuple_flag_other_than_danger_is_refused():
    with pytest.raises(ValueError):
        ui.rows(("a", "x", "url"))


def test_rows_take_rows_as_they_are_and_drop_gaps():
    ready = InlineKeyboardButton(text="r", callback_data="r")
    m = ui.rows(("a", "1"), None, [("b", "2"), None, ("c", "3", "danger")], [None], ready, [])
    got = [[(b.text, b.callback_data, b.style) for b in row] for row in m.inline_keyboard]
    assert got == [[("a", "1", None)], [("b", "2", None), ("c", "3", "danger")], [("r", "r", None)]]


def test_grid_splits_and_skips_none():
    assert ui.grid([1, None, 2, 3, 4], 3) == [[1, 2, 3], [4]]
    assert ui.grid([], 2) == []


def test_tails_take_labels_from_render():
    assert ui.back("x") == (chat.BACK, "x")
    assert ui.to_menu("m:main") == (chat.TO_MENU, "m:main")
    assert ui.back("x", "other") == ("other", "x")


def test_confirm_puts_cancel_first_and_danger_on_the_action():
    m = kb.confirm("back", "do it", "go")
    (row,) = m.inline_keyboard
    assert [(b.text, b.callback_data, b.style) for b in row] == [
        (chat.CONFIRM_CANCEL, "back", None), ("do it", "go", "danger")]
    (safe,) = kb.confirm("back", "do it", "go", danger=False).inline_keyboard
    assert safe[1].style is None


def test_hide_row_is_appended_last_and_keeps_rows():
    base = ui.rows([("a", "1"), ("b", "2")], ("c", "3"))
    m = kb.append_hide_row(base)
    assert m.inline_keyboard[:2] == base.inline_keyboard
    (hide,) = m.inline_keyboard[-1]
    assert (hide.text, hide.callback_data) == (chat.HIDE, HideCB().pack())
    assert len(m.inline_keyboard) == 3
    assert kb.hide_only().inline_keyboard == [[hide]]


def test_cancel_input_menu_and_reply_hide():
    (row,) = kb.cancel_input("set_notify", 7).inline_keyboard
    assert (row[0].text, row[0].callback_data) == (chat.CANCEL, CancelCB(kind="set_notify", ref=7).pack())
    (row,) = kb.to_menu().inline_keyboard
    assert (row[0].text, row[0].callback_data) == (chat.TO_MENU, Menu(action="main").pack())
    assert isinstance(kb.reply_hide(), ReplyKeyboardRemove)


@pytest.mark.parametrize("name", ["BACK", "TO_MENU", "CANCEL", "CONFIRM_CANCEL", "HIDE"])
def test_labels_fit_a_row_of_two(name):
    """Подпись каркаса встаёт в ряд из двух кнопок, не обрезаясь у узкого экрана."""
    assert len(getattr(chat, name)) <= 18

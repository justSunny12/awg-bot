"""Страницы таблицы богатого экрана: срез, ряд листания, шаги пути раздела.

Цена ошибки: устройство не попало ни на одну страницу; список сократился, а страница осталась за его концом — пустая
таблица; кнопка листания ведёт на ту же страницу, и Telegram отвергает правку; путь ведёт не туда, куда панель.
"""
from __future__ import annotations

import pytest

from awgbot.bot import paging
from awgbot.bot.callbacks import Menu, PageCB
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.common import turns
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from tests5.bot.screens.kit.view import buttons, tree

BACK = Menu(action="devices")


@pytest.mark.parametrize("n, total", [(0, 1), (1, 1), (paging.WHOLE, 1), (paging.WHOLE + 1, 2), (20, 2), (21, 3)])
def test_every_row_is_on_exactly_one_page(n, total):
    rows = list(range(n))
    got = [paging.cut(rows, i) for i in range(total)]
    assert [x for chunk, _, _ in got for x in chunk] == rows
    assert [(cur, of) for _, cur, of in got] == [(i, total) for i in range(total)]
    assert all(len(chunk) <= (paging.WHOLE if total == 1 else paging.ROWS) for chunk, _, _ in got)


@pytest.mark.parametrize("asked, cur", [(-1, 0), (1, 1), (7, 1)])
def test_a_page_beyond_the_shrunken_list_is_its_last_one(asked, cur):
    chunk, got, total = paging.cut(list(range(13)), asked)
    assert (got, total) == (cur, 2) and list(chunk)


def _to(cur: int, total: int) -> list[int]:
    datas = [b.attrs["data"] for b in buttons(tree(turns("devs", 0, cur, total, BACK)))]
    got = [PageCB.unpack(d) for d in datas]
    assert all((p.screen, p.back) == ("devs", BACK.pack()) for p in got)
    return [p.page for p in got]


def test_the_pages_turn_in_a_circle():
    assert [_to(cur, 3) for cur in range(3)] == [[2, 1], [0, 2], [1, 0]]


def test_a_single_page_has_no_turns():
    assert turns("devs", 0, 0, 1, BACK) == ""


@pytest.mark.parametrize("role, section", [(ADMIN, "profiles"), (ADMIN, "settings"), (CLIENT, "subscription"),
                                           (CLIENT, "devices"), (INVITED, "devices")])
def test_the_path_leads_where_the_bar_leads(role, section):
    under = bar(role, section, gateways=True, at_root=False)
    assert under is not None
    (root,) = steps(role, section)                          # главная — соседний пункт панели, а не шаг над разделом
    assert root.data == next(b.callback_data for b in under.inline_keyboard[0] if b.text.startswith("•"))
    assert root.label and " " not in root.label
    (home,) = steps(role)
    assert home.data == under.inline_keyboard[0][0].callback_data

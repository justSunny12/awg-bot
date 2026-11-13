"""Чтения доступа через шлюзы для главной администратора (`routing.admin_shown`): видимость, строка
«работает» и сводка слотов — те же, что прежняя шапка брала у прежних имён; бот собирает из сводки
прежний словарь строки шапки.

Цена ошибки: главная над агентом называет не тот слот, несущий трафик, или «жив» у лежащего
запасного; строка слотов без строки «работает» — так прежняя шапка не рисовала.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot.screens import rfaccess as rf
from tests.routingstand import Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def test_without_slots_the_main_screen_has_no_slot_line(st):
    got = st.r.admin_shown()
    assert (got.visible, got.ok, got.line) == (True, True, None)
    assert st.r.routing_admin_status() is None


def test_the_slot_line_is_the_summary_of_the_old_header(st):
    st.slot(1, preferred=1)
    for n in (2, 3):
        st.slot(n)
    st.w.slots[1].label = "lab"
    st.w.devs[1] = SimpleNamespace(name="NASPi")
    st.r.store.set_state("routing_gw_2_up_streak", "3")
    for _ in range(st.r._rt_fail_need()):
        st.r._rt_window_push(3, False)
    got = st.r.admin_shown()
    assert got.ok is True and got.line is not None
    assert rf.admin_info(got.line) == st.r.routing_admin_status()


def test_a_hidden_access_has_neither_the_line_nor_the_summary(st):
    st.slot(1)
    st.w.settings["app.routing.enabled"] = False
    got = st.r.admin_shown()
    assert (got.visible, got.ok, got.line) == (False, None, None)


def test_a_dead_link_says_so_and_keeps_the_summary(st):
    st.slot(1)
    st.r.store.set_state("routing_link_ok", "0")
    got = st.r.admin_shown()
    assert got.ok is False and got.line is not None and got.line.ok is False

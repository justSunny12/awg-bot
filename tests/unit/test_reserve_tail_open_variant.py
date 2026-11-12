"""Вариант «свой хвост гостя после открытия» (`open`) сводки переноса хвоста: в каталоге событий у
обоих видов сводки, стороны строк — те же, что у своего хвоста гостя при возврате права записи
(держатель — основа, хвост — гостевой экземпляр на резерве), а заголовок — свой: о возврате права
записи он не говорит.

Цена ошибки: сводка с вариантом вне каталога; строки «чьё осталось» называют стороны наоборот;
администратор читает о возврате права записи, которого не было.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve_tail as rn
from awgbot.proto import events as ev

pytestmark = pytest.mark.unit


def test_the_variant_is_in_the_catalog_of_both_summaries():
    for kind in (ev.evt_reserveJournal_tail_moved, ev.evt_reserveJournal_tail_replaced):
        assert "open" in ev.CATALOG[kind], kind


def test_the_sides_are_those_of_the_guests_own_tail():
    assert rn.tail_sides("open", "Beta", "Alpha") == rn.tail_sides("rearm", "Beta", "Alpha")
    d = {"kind": "column", "table": "clients", "col": "name", "tail": "Маша", "kept": "Мария", "won": "tail"}
    assert rn.tail_line(d, "Иван", "", "", "Beta", "open", own="Alpha") == \
        rn.tail_line(d, "Иван", "", "", "Beta", "rearm", own="Alpha")


def test_the_heading_is_its_own_and_follows_the_notice_rules():
    moved, rearm = rn.tail_moved("open", "Beta", 3), rn.tail_moved("rearm", "Beta", 3)
    replaced = rn.tail_replaced("open", "Beta", 2, ["строка"], 1)
    title = rn.tail_snap_title("open", "Beta")
    assert moved != rearm and rn._tail_subject("open", "Beta") != rn._tail_subject("rearm", "Beta")
    for text in (moved, replaced, title):
        assert "«Beta»" in text and not text.rstrip().endswith("."), text
        assert rn._tail_subject("open", "Beta") in text, text
    assert moved.endswith(": 3") and "— 1" in replaced

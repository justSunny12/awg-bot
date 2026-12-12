"""Связь бота шлюза с Telegram у сервера (`Channel.bot_heard`) — из адаптера последнего снимка.

Цена ошибки: снимок без поля прочитан как «Telegram не отвечает» — карточка зовёт чинить аплинк, о котором шлюз
ничего не сказал; у шлюза, чей бот перестал работать, висит слово прежнего снимка; мусор в поле доходит до экрана.
"""
from __future__ import annotations

import pytest

from ..cfg._make import ADAPTERS, Sess


def _session(w, n=1):
    w.usable_slot(n)
    return Sess(w, n)


@pytest.mark.parametrize("heard", ["ok", "refused", "unreachable"])
def test_the_word_of_the_snapshot_is_the_fact_of_the_channel(w, heard):
    s = _session(w)
    s.snap(adapters=[{**ADAPTERS[0], "heard": heard}])
    s.settle()
    assert w.slots.channel(1).bot_heard == heard


def test_a_snapshot_without_the_word_is_unknown(w):
    s = _session(w)
    s.snap(adapters=ADAPTERS)
    s.settle()
    ch = w.slots.channel(1)
    assert ch.bot is not None and ch.bot_heard is None


def test_no_snapshot_is_unknown(w):
    w.usable_slot(1)
    assert w.slots.channel(1).bot_heard is None


@pytest.mark.parametrize("junk", ["maybe", 1, True, ["ok"]])
def test_a_word_out_of_the_list_is_unknown(w, junk):
    s = _session(w)
    s.snap(adapters=[{**ADAPTERS[0], "heard": junk}])
    s.settle()
    assert w.slots.channel(1).bot_heard is None


def test_a_bot_that_stopped_working_has_no_word(w):
    s = _session(w)
    s.snap(adapters=[{**ADAPTERS[0], "heard": "unreachable"}])
    s.settle()
    s.snap(adapters=[])
    s.settle()
    ch = w.slots.channel(1)
    assert (ch.bot, ch.bot_heard) == (None, None), "слово прежнего снимка пережило выключенный адаптер"


def test_a_delta_of_the_adapters_changes_the_word(w):
    s = _session(w)
    s.snap(adapters=[{**ADAPTERS[0], "heard": "unreachable"}])
    s.delta(adapters=[{**ADAPTERS[0], "heard": "ok"}])
    s.settle()
    assert w.slots.channel(1).bot_heard == "ok"


def test_a_delta_of_the_adapters_without_the_word_makes_it_unknown(w):
    s = _session(w)
    s.snap(adapters=[{**ADAPTERS[0], "heard": "ok"}])
    s.settle()
    assert w.slots.channel(1).bot_heard == "ok"
    s.delta(adapters=ADAPTERS)
    s.settle()
    assert w.slots.channel(1).bot_heard is None, "слово прежнего снимка пережило адаптер без поля"

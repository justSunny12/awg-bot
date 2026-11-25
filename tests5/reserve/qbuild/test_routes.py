"""Таблица слов кворума в одиночку: порядок, остановка на первом «взял», слово без получателя, сбой обработчика."""
from __future__ import annotations

import logging
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.wire.quorum.words import QMem, QMemOk, QTakeOk, QView
from tests5.reserve.qbuild._units import LOGGER, codes, lines

OK = QMemOk("a", 3)
VIEW = QView(l="a", g=3, w="see", since="", e=1)


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def taker(seen: list[Any], name: str, answer: bool) -> Callable[..., bool]:
    def take(*args: Any) -> bool:
        seen.append((name, *args))
        return answer
    return take


def raiser(seen: list[Any], name: str) -> Callable[..., bool]:
    def take(*args: Any) -> bool:
        seen.append((name, *args))
        raise RuntimeError("DUMMY")
    return take


# ── канал пары ───────────────────────────────────────────────────────────────
def test_pair_handlers_are_called_in_the_order_they_were_registered(caplog):
    """Цена ошибки: сторона кандидата получает слово раньше стороны лидера и берёт чужое."""
    routes, seen = Routes(), []
    for name in ("first", "second", "third"):
        routes.on(QMemOk, taker(seen, name, False))
    assert routes.pair(OK) is False
    assert seen == [("first", OK), ("second", OK), ("third", OK)]


def test_the_first_pair_handler_that_takes_the_word_stops_it(caplog):
    """Цена ошибки: одно слово исполняют две стороны."""
    routes, seen = Routes(), []
    routes.on(QMemOk, taker(seen, "first", False))
    routes.on(QMemOk, taker(seen, "second", True))
    routes.on(QMemOk, taker(seen, "third", True))
    assert routes.pair(OK) is True
    assert [name for name, _ in seen] == ["first", "second"]
    assert "qword_unrouted" not in codes(caplog)


def test_a_pair_handler_registered_after_a_word_was_dealt_is_used(caplog):
    """Цена ошибки: сторона, собранная позже, слов не получает до перезапуска."""
    routes, seen = Routes(), []
    assert routes.pair(OK) is False
    routes.on(QMemOk, taker(seen, "late", True))
    assert routes.pair(OK) is True and seen == [("late", OK)]
    assert len(lines(caplog, "qword_unrouted")) == 1, "строка — только о первом слове"


def test_a_raising_pair_handler_passes_its_error_to_the_caller(caplog):
    """Цена ошибки: сбой стороны выглядит для сессии принятым словом — подтверждение уходит, слово потеряно."""
    routes, seen = Routes(), []
    routes.on(QMemOk, raiser(seen, "first"))
    routes.on(QMemOk, taker(seen, "second", True))
    with pytest.raises(RuntimeError):
        routes.pair(OK)
    assert [name for name, _ in seen] == ["first"], "следующему обработчику слово не идёт"
    assert "qword_unrouted" not in codes(caplog)


def test_a_pair_word_nobody_handles_is_one_line_with_its_kind(caplog):
    """Цена ошибки: слово без получателя пропадает молча — расхождение сборок сторон не видно."""
    routes, seen = Routes(), []
    routes.on(QMemOk, taker(seen, "other", True))
    assert routes.pair(QMem(l="b", g=1, members=("a", "b"))) is False
    assert seen == [] and lines(caplog, "qword_unrouted") == [("qword_unrouted", "qmem")]


def test_a_pair_handler_may_register_another_one(caplog):
    """Цена ошибки: регистрация из обработчика вешает раздачу слов на замке таблицы."""
    routes, seen = Routes(), []

    def first(word: QMemOk) -> bool:
        routes.on(QMemOk, taker(seen, "added", True))
        return False
    routes.on(QMemOk, first)
    assert routes.pair(OK) is False, "новый обработчик — со следующего слова: раздача идёт по снимку перечня"
    assert routes.pair(OK) is True and seen == [("added", OK)]


# ── слова своих шлюзов ───────────────────────────────────────────────────────
def test_gateway_handlers_get_the_slot_in_registration_order(caplog):
    """Цена ошибки: взгляд шлюза приписан другому слоту."""
    routes, seen = Routes(), []
    routes.on_gw(QView, taker(seen, "first", False))
    routes.on_gw(QView, taker(seen, "second", False))
    assert routes.gw(2, VIEW) is False
    assert seen == [("first", 2, VIEW), ("second", 2, VIEW)]
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 2, "qview")]


def test_the_first_gateway_handler_that_takes_the_word_stops_it(caplog):
    """Цена ошибки: взгляд о сервере линии уходит ещё и счёту кандидата."""
    routes, seen = Routes(), []
    routes.on_gw(QView, taker(seen, "first", True))
    routes.on_gw(QView, taker(seen, "second", True))
    assert routes.gw(1, VIEW) is True
    assert seen == [("first", 1, VIEW)] and "gwword_unrouted" not in codes(caplog)


def test_a_gateway_handler_registered_later_is_used(caplog):
    """Цена ошибки: ответы шлюзов кандидату теряются, пока служба не перезапущена."""
    routes, seen = Routes(), []
    word = QTakeOk("a", 1, 1)
    assert routes.gw(1, word) is False
    routes.on_gw(QTakeOk, taker(seen, "late", True))
    assert routes.gw(1, word) is True and seen == [("late", 1, word)]
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 1, "qtake_ok")]


def test_a_raising_gateway_handler_passes_its_error_to_the_caller(caplog):
    """Цена ошибки: сбой обработчика записан как «слово без получателя» — причина не видна."""
    routes, seen = Routes(), []
    routes.on_gw(QView, raiser(seen, "first"))
    routes.on_gw(QView, taker(seen, "second", True))
    with pytest.raises(RuntimeError):
        routes.gw(1, VIEW)
    assert [name for name, *_ in seen] == ["first"] and "gwword_unrouted" not in codes(caplog)


def test_the_pair_table_and_the_gateway_table_do_not_mix(caplog):
    """Цена ошибки: слово шлюза исполняется как слово второго сервера."""
    routes, seen = Routes(), []
    routes.on(QView, taker(seen, "pair", True))
    assert routes.gw(1, VIEW) is False and seen == []
    routes.on_gw(QView, taker(seen, "gw", True))
    assert routes.pair(VIEW) is True and routes.gw(1, VIEW) is True
    assert seen == [("pair", VIEW), ("gw", 1, VIEW)]

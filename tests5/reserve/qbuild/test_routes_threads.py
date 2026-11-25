"""Таблица слов кворума под повторным входом и из двух потоков: обработчики зовутся вне замка таблицы, по снимку."""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.wire.quorum.words import QMem, QMemOk, QView
from tests5.reserve.qbuild._units import LOGGER, lines

OK = QMemOk("a", 3)
MEM = QMem(l="b", g=1, members=("a", "b"))
VIEW = QView(l="a", g=3, w="see", since="", e=1)
WAIT_S = 10


@pytest.fixture(autouse=True)
def _journal(caplog: Any) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def finished(fn: Callable[[], Any]) -> list[Any]:
    """Исход вызова в отдельном потоке; вызов, который не вернулся, — отказ теста, а не зависший прогон."""
    out: list[Any] = []
    worker = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    worker.start()
    worker.join(WAIT_S)
    assert not worker.is_alive(), "раздача слова не вернулась: обработчик зван под замком таблицы"
    return out


def test_a_gateway_handler_may_register_another_one(caplog: Any) -> None:
    """Цена ошибки: сторона кандидата, называющая обработчик из обработчика слова шлюза, вешает канал слота."""
    routes, seen = Routes(), []

    def added(slot: int, word: QView) -> bool:
        seen.append(("added", slot, word))
        return True

    def first(slot: int, word: QView) -> bool:
        routes.on_gw(QView, added)
        return False
    routes.on_gw(QView, first)
    assert finished(lambda: routes.gw(1, VIEW)) == [False], "новый обработчик — со следующего слова: раздача по снимку"
    assert seen == []
    assert finished(lambda: routes.gw(2, VIEW)) == [True] and seen == [("added", 2, VIEW)]
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 1, "qview")]


def test_a_pair_handler_may_deal_words_of_both_tables(caplog: Any) -> None:
    """Цена ошибки: обработчик, который сам раздаёт слово (своё либо шлюза), встаёт на замке таблицы навсегда."""
    routes, seen = Routes(), []

    def nested(word: QMemOk) -> bool:
        seen.append(("pair", routes.pair(MEM)))
        seen.append(("gw", routes.gw(1, VIEW)))
        return True
    routes.on(QMemOk, nested)
    routes.on(QMem, lambda word: True)
    routes.on_gw(QView, lambda slot, word: True)
    assert finished(lambda: routes.pair(OK)) == [True]
    assert seen == [("pair", True), ("gw", True)]


def test_a_gateway_handler_may_deal_words_of_both_tables(caplog: Any) -> None:
    """Цена ошибки: взгляд шлюза, по которому сторона сама говорит слово по таблице, вешает сессию шлюза."""
    routes, seen = Routes(), []

    def nested(slot: int, word: QView) -> bool:
        seen.append(("pair", routes.pair(OK)))
        seen.append(("gw", routes.gw(slot, MEM)))
        return True
    routes.on_gw(QView, nested)
    routes.on(QMemOk, lambda word: True)
    assert finished(lambda: routes.gw(2, VIEW)) == [True]
    assert seen == [("pair", True), ("gw", False)]
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 2, "qmem")]


@pytest.mark.parametrize("table", ["pair", "gw"])
def test_a_registration_from_another_thread_does_not_wait_for_a_running_handler(caplog: Any, table: Any) -> None:
    """Цена ошибки: сборка стороны кандидата ждёт, пока сторона лидера исполняет слово, — старт стоит за сетью."""
    routes, seen = Routes(), []
    inside, release = threading.Event(), threading.Event()

    def slow(*args: Any) -> bool:
        inside.set()
        release.wait(WAIT_S)
        return False

    def late(*args: Any) -> bool:
        seen.append(args)
        return True

    if table == "pair":
        routes.on(QMemOk, slow)
        deal: Callable[[], bool] = lambda: routes.pair(OK)
        register: Callable[[], None] = lambda: routes.on(QMemOk, late)
    else:
        routes.on_gw(QView, slow)
        deal = lambda: routes.gw(1, VIEW)
        register = lambda: routes.on_gw(QView, late)
    out: list[bool] = []
    worker = threading.Thread(target=lambda: out.append(deal()), daemon=True)
    worker.start()
    try:
        assert inside.wait(WAIT_S), "раздача не дошла до обработчика"
        finished(register)
        assert worker.is_alive(), "обработчик всё это время исполнял слово"
    finally:
        release.set()
        worker.join(WAIT_S)
    assert out == [False] and seen == [], "идущая раздача — по снимку: названный после неё слова не видит"
    assert deal() is True and len(seen) == 1

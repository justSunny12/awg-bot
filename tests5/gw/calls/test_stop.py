"""Остановка агента шлюза после исполненного вызова сервера: доля потоков вызовов закрывается вместе с процессом.

Цена ошибки: простаивающий поток незакрытого пула держит выход процесса до его предела — каждая остановка агента
шлюза (обновление, откат, перезапуск) после первого же нажатия во вкладке шлюза длится больше минуты.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent import main as agent_main

from ._kit import Rig, req

pytestmark = pytest.mark.unit


def _pool() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("gw-calls")]


def test_after_the_stop_no_thread_of_the_calls_holds_the_exit():
    before = frozenset(threading.enumerate())
    rig = Rig()
    rig.call(req("t.look"))
    rig.answer()
    assert agent_main.unfinished(0.2, before=before), "вызов не занял потока пула — проверять нечего"
    rig.halt.set()
    assert agent_main.unfinished(5.0, before=before) == [], "поток вызовов пережил остановку"


def test_a_call_that_comes_after_the_stop_is_refused_as_closing():
    before = _pool()                                     # потоки пулов прочих тестов процесса
    rig = Rig()
    rig.halt.set()
    rig.call(req("t.look"))
    _how, got = rig.answer()
    assert "closing" in repr(got) and _pool() == before

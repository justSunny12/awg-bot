"""Остановка планировщика, пришедшая между сверкой отметки и ожиданием потока, не ждёт срока ожидания.

Цена ошибки: остановка процесса ждёт поток планировщика до минуты — вход процесса укладывается в свой предел
остановки только потому, что поток не держат.
"""
from __future__ import annotations

import threading
from typing import Any

from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make


class Engine:
    def add_job(self, func: Any, trigger: str, **kw: Any) -> Any:
        return object()


def test_a_stop_mark_set_after_the_check_ends_the_loop_without_waiting():
    fired = threading.Event()
    box: list[Any] = []

    def mono() -> float:
        if threading.current_thread().name == "kernel.sched" and not fired.is_set():
            # отметка остановки после сверки потока, её пробуждение — до ожидания (как `stop()` в этом окне)
            box[0]._stop.set()                           # noqa: SLF001
            fired.set()
        return 1000.0

    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)
    box.append(s)
    s.start()
    assert fired.wait(10), "поток планировщика не дошёл до сверки сроков"
    loop = next(t for t in s._threads if t.name == "kernel.sched")    # noqa: SLF001
    loop.join(timeout=10)
    alive = loop.is_alive()
    s.stop(limit=1)
    assert not alive, "поток планировщика ждёт весь срок после остановки"

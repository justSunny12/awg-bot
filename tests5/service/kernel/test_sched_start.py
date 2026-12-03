"""Планировщик ядра на старте и при остановке: расписания пересчитываются по настройкам на момент старта (такты
регистрируются раньше первой сверки настроек), остановка ждёт идущих ходов вне расписания и исполнителя.

Цена ошибки: настройка расписания из файла не действует до первой правки (сброс трафика и резервная копия идут не в
назначенное время); ход, начатый перед остановкой, обрывается выходом процесса посреди действия.
"""
from __future__ import annotations

import threading
from typing import Any

from awgbot.agent.kernel.sched import Every, Job, OnDemand, Period
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make

LIMIT_S = 10.0


class Engine:
    def __init__(self, running: bool = False) -> None:
        self.added: list[dict[str, Any]] = []
        self.running = running
        self.ended: list[bool] = []

    def add_job(self, func: Any, trigger: str, **kw: Any) -> None:
        self.added.append(kw)

    def start(self) -> None:
        self.running = True

    def shutdown(self, wait: bool = False) -> None:
        self.ended.append(wait)
        self.running = False


def _of(engine: Engine, name: str) -> list[dict[str, Any]]:
    return [kw for kw in engine.added if kw.get("id") == name]


def test_the_start_recounts_the_schedules_by_the_settings_of_the_moment():
    minutes = {"poll": 5}
    engine = Engine()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    s.add_all([Job("traffic.poll", lambda: Every(minutes["poll"] * 60), lambda: None),
               Job("health.watch", Period("monitor"), lambda: None),
               Job("routing.watch", Period("monitor"), lambda: None),
               Job("traffic.sync", OnDemand(), lambda: None)])
    monitors = len(_of(engine, "kernel.monitor"))
    minutes["poll"] = 17                                 # первая сверка настроек — между регистрацией и стартом
    s.start()
    try:
        assert _of(engine, "traffic.poll")[-1]["seconds"] == 17 * 60
        assert len(_of(engine, "kernel.monitor")) == monitors + 1, "период monitor поставлен не один раз"
        assert _of(engine, "traffic.sync") == []
    finally:
        s.stop()


def test_a_running_engine_is_not_recounted():
    engine = Engine(running=True)
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    s.add_all([Job("traffic.poll", Every(300), lambda: None)])
    before = len(engine.added)
    s.start()
    s.stop()
    assert len(engine.added) == before


def test_the_stop_waits_for_a_run_that_is_going_and_for_the_engine():
    inside, gate = threading.Event(), threading.Event()
    order: list[str] = []

    def slow() -> None:
        inside.set()
        gate.wait(LIMIT_S)
        order.append("done")
    engine = Engine()
    s: Scheduler = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER)
    s.add_all([Job("traffic.sync", OnDemand(), slow)])
    s.start()
    s.timer().wake("traffic.sync")
    assert inside.wait(LIMIT_S), "ход вне расписания не начался"

    def stopping() -> None:
        s.stop()
        order.append("stopped")
    stopper = threading.Thread(target=stopping)
    stopper.start()
    for _ in range(int(LIMIT_S / 0.01)):                 # остановка объявлена — ход ещё держится за затвор
        if s._stop.is_set():
            break
        threading.Event().wait(0.01)
    gate.set()
    stopper.join(LIMIT_S)
    assert order == ["done", "stopped"], "остановка не дождалась идущего хода"
    assert engine.ended == [True], "исполнитель остановлен без ожидания своих ходов"

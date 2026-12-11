"""Такт с расписанием `OnStart`: старт планировщика ставит его один раз через `delay` секунд; такт по просьбе на
старте не ставится.

Цена ошибки: такт старта без постановки не идёт вовсе — память процесса, которую он восстанавливает (сторож канала
шлюза: «конфига линка нет», погашенный клиент), остаётся пустой до случайной побудки.
"""
from __future__ import annotations

import threading

from awgbot.agent.kernel.sched import Job, OnDemand, OnStart
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make
from .test_sched_start import LIMIT_S, Engine

NOW = 1000.0                                         # монотонные часы стоят: отложенный запуск не наступает сам


def test_the_start_defers_a_job_at_start_by_its_delay_and_leaves_one_on_demand():
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=lambda: NOW)
    s.add_all([Job("traffic.sync", OnStart(300), lambda: None), Job("traffic.poll", OnDemand(), lambda: None)])
    assert s.due() == {}
    s.start()
    try:
        assert s.due() == {"traffic.sync": 300.0}
    finally:
        s.stop()


def test_a_job_at_start_without_delay_runs_right_after_the_start():
    ran = threading.Event()
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=lambda: NOW)
    s.add_all([Job("traffic.sync", OnStart(), ran.set)])
    s.start()
    try:
        assert ran.wait(LIMIT_S), "такт старта не пошёл после старта планировщика"
    finally:
        s.stop()

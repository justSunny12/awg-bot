"""Просьбы модуля о своём такте (`Timer.after`, `Timer.cancel`) и поводы разбудить его (коммит нижнего) — разные
ячейки: отложенный запуск заменяется и снимается, повод — нет.

Цена ошибки: такт с `wake`, попросивший себя через час, не узнаёт о записи нижнего модуля до этого часа; снятый
отложенный запуск уносит и ждущий повод — такт не исполняется вовсе до следующего коммита.
"""
from __future__ import annotations

import ast
import threading
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import sched as sched_mod
from awgbot.agent.kernel.db import Commit
from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make

NAME = "traffic.sync"
LOWER = Commit("data", frozenset({"devices"}))


class Engine:
    def add_job(self, func: Any, trigger: str, **kw: Any) -> Any:
        return object()


class Mono:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _sched(run: Any = lambda: None) -> Any:
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=Mono())
    s.add_all([Job(NAME, OnDemand(), run, wake=("devices",))])
    return s


def test_a_deferred_run_does_not_push_back_a_waiting_reason():
    s = _sched()
    s.committed(LOWER)
    s.timer().after(NAME, 3600)
    assert s.due() == {NAME: 0.0}, "отложенный запуск отодвинул повод от коммита нижнего"


def test_cancel_takes_off_the_deferred_run_and_leaves_the_waiting_reason():
    s = _sched()
    s.timer().after(NAME, 3600)
    s.committed(LOWER)
    s.timer().cancel(NAME)
    assert s.due() == {NAME: 0.0}, "снятие отложенного запуска сняло и повод"
    s2 = _sched()
    s2.timer().after(NAME, 3600)
    s2.timer().cancel(NAME)
    assert s2.due() == {}


def test_a_deferred_run_replaces_the_previous_deferred_run():
    s = _sched()
    s.timer().after(NAME, 30)
    s.timer().after(NAME, 3600)
    assert s.due() == {NAME: 3600.0}, "отложенный запуск не заменил прежний"


def test_the_deferred_run_stays_after_the_reason_has_run():
    ran = threading.Event()
    s = _sched(lambda: ran.set())
    s.timer().after(NAME, 3600)
    s.committed(LOWER)
    s.start()
    try:
        assert ran.wait(10), "повод не исполнил такт"
        assert s.due() == {NAME: 3600.0}, "исполненный повод унёс отложенный запуск"
    finally:
        s.stop(1.0)


def _imports(module: Any) -> list[tuple[str, tuple[str, ...]]]:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return [(n.module or "", tuple(a.name for a in n.names)) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]


def test_the_contract_of_jobs_does_not_import_its_execution_and_the_execution_takes_no_private_names():
    from awgbot.agent.kernel import schedlog, schedrun, schedtask
    assert not [m for m, _ in _imports(sched_mod) if m.startswith("sched") or m.startswith("awgbot.agent.kernel.sched")], \
        "договор тактов импортирует исполнение — круговой импорт"
    for module in (schedrun, schedlog, schedtask):
        private = [n for m, names in _imports(module) if m == "sched" for n in names if n.startswith("_")]
        assert not private, f"{module.__name__} берёт внутренние имена договора: {private}"

"""Наблюдатель настроек — долгая задача: живёт до остановки процесса и останавливается с ним.

Цена ошибки: наблюдатель, которого никто не останавливает, переживает базу и сверяет файлы после выхода; задача,
вышедшая раньше остановки (каталог не назван, нет библиотеки наблюдателя), перезапускается раннером задач с паузой
и строкой журнала без конца.
"""
from __future__ import annotations

import threading

from awgbot.agent.settings import _watch
from awgbot.agent.settings.starts import Steps
from tests5.roles._make import run_task

from . import _make


def _observers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if type(t).__module__.startswith("watchdog") and t.is_alive()]


def test_the_watch_is_a_task_and_not_a_start_step(tmp_path):
    st = _make.stand(tmp_path)
    assert [s.name for s in st.built.starts] == [_make.LOAD]
    assert [t.name for t in st.built.tasks] == [_make.WATCH]


def test_the_watch_task_runs_until_stop_and_takes_its_observer_with_it(tmp_path):
    st = _make.stand(tmp_path)
    before = set(_observers())
    errors, looked, ended = run_task(st.task(_make.WATCH))
    assert (errors, looked, ended) == ([], True, True)
    assert set(_observers()) <= before, "наблюдатель жив после остановки задачи"


def test_a_watch_without_dirs_still_waits_for_the_stop(tmp_path):
    steps = Steps(events=None, decls={}, sweeper=None, owners=lambda: None, dirs=(),   # type: ignore[arg-type]
                  busy=lambda: False, changed=None)
    assert run_task(steps.tasks()[0]) == ([], True, True)


def test_a_watch_that_could_not_start_still_waits_for_the_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(_watch.Watch, "start", lambda self: None)
    st = _make.stand(tmp_path)
    assert run_task(st.task(_make.WATCH)) == ([], True, True)

"""Наблюдатели настроек, поднятые тестом, останавливаются после него; на macOS наблюдатель — на kqueue; пауза
наблюдателя — короткая.

Пауза (`_watch.DEBOUNCE_S`, 1 с в работе) схлопывает серию событий одной правки; длину её не проверяет ни один тест,
а ждал её каждый тест правки руками — по секунде, иные два-три раза. Схлопывание серии держит свой тест
(`test_watch.py`), он от длины паузы не зависит.

Почему не FSEvents (выбор библиотеки на macOS по умолчанию): события ему отдаёт служба системы, общая для всех
процессов машины, и под потоком правок файлов в других местах (полный прогон, сборка, индексация) она теряет
событие уже поднятого наблюдателя — правка не приходит ни через 10, ни через 40 секунд, хотя наблюдатель ждал
её не одну секунду. kqueue — очередь ядра над каждым файлом каталога, как inotify Linux, где агент и работает:
поставлен — значит слышит, без посредника, который может отстать.
"""
from __future__ import annotations

import sys

import pytest

from ._make import stop_watches


@pytest.fixture(autouse=True)
def _watches_stopped(request):
    if "tmp_path" in request.fixturenames:
        # каталог теста — зависимость этой обвязки: он удаляется после остановки наблюдателя над ним, не до неё
        request.getfixturevalue("tmp_path")
    yield
    stop_watches()


@pytest.fixture(autouse=True)
def _short_pause(monkeypatch):
    from awgbot.agent.settings import _watch
    monkeypatch.setattr(_watch, "DEBOUNCE_S", 0.05)


@pytest.fixture(autouse=True)
def _kernel_queue_watcher(monkeypatch):
    if sys.platform == "darwin":
        import watchdog.observers as observers
        from watchdog.observers.kqueue import KqueueObserver
        monkeypatch.setattr(observers, "Observer", KqueueObserver)
    yield

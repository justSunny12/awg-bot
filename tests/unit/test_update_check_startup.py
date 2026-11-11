"""Стартовая проверка обновлений: не чаще расписания и без трассировки отмены.

Без доступа к Telegram бот перезапускается каждые ~10 с, и разовая проверка на
старте каждый раз шла на GitHub (список релизов) — строго периодический запрос
маячком. Теперь проверка отмечает время и версию установки до запроса
(`update_checked_at`), а стартовая в сеть не идёт, пока с прошлой проверки той
же версии не прошёл обычный интервал расписания (сутки, неделя, 28 дней);
после обновления (другая версия) — идёт сразу, как и было задумано: следующая
ступень видна, не дожидаясь утра. Плановая проверка идёт всегда. Отмена
задания остановкой бота — не ошибка: строка в журнал, без трассировки.

Цена ошибки: запрос к GitHub каждые 10 с с одного адреса; стартовая проверка,
пропущенная после обновления, — следующая ступень набора видна только завтра;
трассировка CancelledError на каждой остановке — шум, за которым не видно
настоящих отказов.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from types import SimpleNamespace

import pytest

from awgbot.common import config, settings

pytestmark = pytest.mark.unit

KEY = "update_checked_at"


def _note(services, *, version: str | None = None, ago: float = 0) -> None:
    services.db.set_state(KEY, json.dumps({"version": version or config.INSTALLED_VERSION,
                                           "at": int(time.time() - ago)}))


@pytest.fixture()
def schedule(monkeypatch):
    def put(value: str) -> None:
        monkeypatch.setitem(settings._cache, "updates", {**settings._cache.get("updates", {}), "poll_schedule": value})
    return put


# ── отметка и интервал ──────────────────────────────────────────────────────

def test_without_a_mark_the_startup_check_goes(services):
    assert services.update_check_recent() is False


def test_a_check_marks_the_time_and_the_version_before_going_out(services):
    services.update_check_note()
    data = services.db.get_state_json(KEY, {})
    assert data["version"] == config.INSTALLED_VERSION and abs(data["at"] - time.time()) < 60
    assert services.update_check_recent() is True


@pytest.mark.parametrize("sch, ago, recent", [
    ("day", 3600, True), ("day", 25 * 3600, False),
    ("week", 3 * 86400, True), ("week", 8 * 86400, False),
    ("month", 20 * 86400, True), ("month", 29 * 86400, False),
    ("never", 20 * 86400, True),                       # прежнее never — как месяц
    ("bogus", 25 * 3600, False),                       # неизвестное — как сутки
])
def test_the_interval_is_that_of_the_schedule(services, schedule, sch, ago, recent):
    schedule(sch)
    _note(services, ago=ago)
    assert services.update_check_recent() is recent


def test_another_version_goes_at_once(services):
    """После обновления (или отката) — сразу: цель другой версии ещё не известна."""
    _note(services, version="0.0.1", ago=60)
    assert services.update_check_recent() is False


@pytest.mark.parametrize("kind", ["at-text", "at-bool", "not-json", "future"])
def test_a_mark_that_does_not_read_or_lies_in_the_future_goes(services, kind):
    ver = config.INSTALLED_VERSION
    text = {"at-text": json.dumps({"version": ver, "at": "x"}),
            "at-bool": json.dumps({"version": ver, "at": True}),
            "not-json": "not json",
            "future": json.dumps({"version": ver, "at": int(time.time()) + 3600})}[kind]   # часы отступили
    services.db.set_state(KEY, text)
    assert services.update_check_recent() is False


# ── задания планировщика ────────────────────────────────────────────────────

def _jobs(services, monkeypatch):
    from awgbot.runtime.scheduler import setup_scheduler
    asked: list[int] = []

    def update_next():
        asked.append(1)
        return None
    monkeypatch.setattr(services, "update_next", update_next)
    sch = setup_scheduler(services, SimpleNamespace(), services.db)
    return sch.get_job("update_check_startup").func, sch.get_job("update_check").func, asked


async def test_a_startup_right_after_a_check_does_not_go_out(services, monkeypatch, caplog):
    startup, _, asked = _jobs(services, monkeypatch)
    await startup()
    assert len(asked) == 1, "первый старт — в сеть"
    caplog.set_level(logging.INFO, logger="awgbot.scheduler")
    for _ in range(5):                                   # перезапуски без Telegram
        await startup()
    assert len(asked) == 1, f"стартовая проверка ходила в сеть {len(asked)} раз"
    assert "update_check: на старте без запроса — прошлая проверка была недавно, следующая — по расписанию" \
        in caplog.text


async def test_the_scheduled_check_goes_out_whatever_the_mark(services, monkeypatch):
    _, scheduled, asked = _jobs(services, monkeypatch)
    _note(services, ago=10)
    await scheduled()
    await scheduled()
    assert len(asked) == 2
    assert services.update_check_recent() is True, "плановая проверка не отметила поход"


async def test_after_an_update_the_startup_check_goes_out(services, monkeypatch):
    startup, _, asked = _jobs(services, monkeypatch)
    _note(services, version="0.0.1", ago=10)
    await startup()
    assert len(asked) == 1


async def test_a_check_cut_by_the_stop_is_not_an_error(services, monkeypatch, caplog):
    """Остановка бота отменяет задание посреди запроса: задание выходит тихо —
    планировщику нечего записывать трассировкой."""
    from awgbot.runtime.scheduler import setup_scheduler
    entered, release = threading.Event(), threading.Event()

    def update_scan():
        entered.set()
        release.wait(10)
        return None
    monkeypatch.setattr(services, "update_scan", update_scan)
    job = setup_scheduler(services, SimpleNamespace(), services.db).get_job("update_check_startup").func
    caplog.set_level(logging.INFO, logger="awgbot.scheduler")
    task = asyncio.create_task(job())
    assert await asyncio.to_thread(entered.wait, 10), "проверка не дошла до запроса"
    task.cancel()
    try:
        assert await task is None
    finally:
        release.set()
    assert "update_check: прервана остановкой бота" in caplog.text
    assert "Traceback" not in caplog.text and not [r for r in caplog.records if r.levelno >= logging.WARNING]

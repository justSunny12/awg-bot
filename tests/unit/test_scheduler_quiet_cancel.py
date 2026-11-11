"""Остановка бота без Telegram: журнал без трассировок.

- задание планировщика, отменённое остановкой (планировщик снимает идущие
  задания), — одна строка журнала, а не «Job … raised an exception» с
  трассировкой CancelledError; правило общее для всех заданий всех трёх
  планировщиков (JobScheduler), а не по заданию;
- недоступный Telegram на выходе — одна строка с причиной и код 1 (systemd
  перезапустит), без трассировки TelegramNetworkError.

Цена ошибки: без Telegram бот перезапускается каждые несколько секунд, и десятки
трассировок на каждый выход заслоняли в журнале всё остальное; отменённое
задание, принятое за успех без следа, — тоже плохо: строка остаётся.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys

import pytest

from awgbot.runtime.scheduler.common import JobScheduler, quiet_cancel
from tests.botscript import ROOT

pytestmark = pytest.mark.unit


def test_a_cancelled_job_leaves_one_line_and_no_error(caplog):
    started = asyncio.Event()

    async def job_monitor():
        started.set()
        await asyncio.sleep(3600)

    async def go():
        task = asyncio.get_running_loop().create_task(quiet_cancel(job_monitor)())
        await started.wait()
        task.cancel()
        return await task

    with caplog.at_level(logging.INFO, logger="awgbot.scheduler"):
        assert asyncio.run(go()) is None
    assert [r.getMessage() for r in caplog.records] == ["задание job_monitor прервано остановкой бота"]


def test_other_errors_go_through_and_the_name_stays():
    async def job_poll():
        raise RuntimeError("DUMMY")

    wrapped = quiet_cancel(job_poll)
    assert wrapped.__name__ == "job_poll" and asyncio.iscoroutinefunction(wrapped)
    with pytest.raises(RuntimeError):
        asyncio.run(wrapped())

    def plain():
        return 1
    assert quiet_cancel(plain) is plain


def test_every_job_of_the_scheduler_is_wrapped_and_the_shutdown_is_quiet(caplog):
    """Настоящий планировщик: идущее задание, снятое остановкой, — без записи
    исполнителя apscheduler об ошибке."""
    started = asyncio.Event()

    async def job_monitor():
        started.set()
        await asyncio.sleep(3600)

    async def go():
        sched = JobScheduler(timezone="UTC")
        sched.add_job(job_monitor, "date", id="monitor")
        sched.start()
        await asyncio.wait_for(started.wait(), 30)
        sched.shutdown(wait=False)
        for _ in range(10):                          # отменённая задача доходит до конца за несколько оборотов цикла
            await asyncio.sleep(0)

    with caplog.at_level(logging.INFO):
        asyncio.run(go())
    said = [r.getMessage() for r in caplog.records]
    assert "задание job_monitor прервано остановкой бота" in said, said
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR], said


@pytest.mark.parametrize("module, setup", [("client", "setup_scheduler"), ("gateway", "setup_gateway_scheduler"),
                                           ("guest", "setup_guest_scheduler")])
def test_all_three_schedulers_are_built_on_the_quiet_one(module, setup):
    import importlib
    import inspect
    src = inspect.getsource(importlib.import_module(f"awgbot.runtime.scheduler.{module}"))
    assert "JobScheduler(" in src and "AsyncIOScheduler(" not in src, module


def test_a_telegram_that_does_not_answer_is_one_line_on_exit(tmp_path):
    """Выход без Telegram: строка с причиной, код 1, без трассировки."""
    prog = (
        "import sys, awgbot.__main__ as entry\n"
        "from aiogram.exceptions import TelegramNetworkError\n"
        "from aiogram.methods import GetMe\n"
        "async def main():\n"
        "    raise TelegramNetworkError(method=GetMe(), message='Cannot connect to host api.telegram.org:443')\n"
        "entry.main = main\n"
        "entry.run_default()\n")
    r = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, timeout=60, cwd=str(tmp_path),
                       env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)})
    assert r.returncode == 1, r.stderr
    assert "Traceback" not in r.stderr, r.stderr
    lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
    assert lines == ["[awg-bot] Telegram недоступен (HTTP Client says - Cannot connect to host api.telegram.org:443) "
                     "— выхожу, systemd перезапустит"], lines


def test_other_failures_on_exit_still_show_their_trace(tmp_path):
    prog = ("import awgbot.__main__ as entry\n"
            "async def main():\n    raise RuntimeError('DUMMY')\n"
            "entry.main = main\nentry.run_default()\n")
    r = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, timeout=60, cwd=str(tmp_path),
                       env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)})
    assert r.returncode == 1 and "Traceback" in r.stderr and "RuntimeError: DUMMY" in r.stderr

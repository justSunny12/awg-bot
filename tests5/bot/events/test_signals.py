"""Сигналы цикла очереди: сброс кэша входа по актору и всем, пояс заново, номер сигнала поколениями — на каждом
привете с нуля, а ответ ожидания, начатого до привета, номер не поднимает; после перезапуска агента сигналы нового
процесса доходят."""
from __future__ import annotations

import asyncio
import json
import threading

from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot.events._queue import Rig


async def test_access_changed_forgets_the_actor_or_everyone(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.signal(1, "sig_access_changed", json.dumps({"actor": "telegram:77"}))
        r.queue.signal(2, "sig_access_changed", "{}")
        r.start()
        await until(lambda: len(r.forgot) == 2)
        assert r.forgot == ["telegram:77", None]
        await until(lambda: len(r.queue.waits) >= 2)
        assert r.queue.waits[1] == 2, "следующее ожидание — после последнего номера"


async def test_settings_changed_rereads_the_zone_and_forgets_everyone(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.signal(1, "sig_settings_changed", json.dumps({"keys": ["timezone"]}))
        r.start()
        await until(lambda: r.rezoned == 1 and r.forgot == [None])


async def test_a_wait_begun_before_the_hello_does_not_raise_the_number(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.block = threading.Event()
        r.start()
        await until(lambda: len(r.queue.waits) == 1)
        r.queue.signal(40, "sig_access_changed", "{}")
        r.loop.connected()                               # привет, пока ожидание ещё в пути
        r.queue.block.set()
        r.queue.block = None
        await until(lambda: len(r.queue.waits) >= 3)
        assert r.queue.waits[1] == 0, "ответ прежнего поколения номер не поднял"
        assert r.forgot[:2] == [None, None], "его сигналы исполнены, и следующий ответ отдал их снова"


async def test_skipped_numbers_in_one_generation_reread_everything(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.signal(1, "sig_access_changed", json.dumps({"actor": "telegram:77"}))
        r.start()
        await until(lambda: r.forgot == ["telegram:77"] and len(r.queue.waits) >= 2)
        assert r.rezoned == 0
        with r.queue.cond:
            r.queue.signals.clear()                      # ответы с номерами 2…4 потерялись
        r.queue.signal(5, "sig_access_changed", json.dumps({"actor": "telegram:78"}))
        await until(lambda: r.rezoned == 1)
        assert r.forgot[1:] == ["telegram:78", None], "пропуск — пояс заново и сброс кэша всех"


async def test_a_hello_in_the_middle_of_the_check_runs_the_check_again(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.hold_waiting = threading.Event()
        r.start()
        await until(lambda: r.queue.waitings == 1)
        r.loop.connected()                               # привет, пока сверка ждёт ответа
        r.queue.hold_waiting.set()
        await until(lambda: r.queue.waitings == 2)


async def test_a_zone_not_received_does_not_raise_the_signal_number(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        calls: list[int] = []

        async def flaky() -> None:
            calls.append(1)
            if len(calls) == 1:
                raise ConnectionError("DUMMY")
        r.loop._rezone = flaky                           # type: ignore[method-assign]
        r.queue.signal(1, "sig_settings_changed", json.dumps({"keys": ["timezone"]}))
        r.start()
        await until(lambda: len(r.queue.waits) >= 3)
        assert r.queue.waits[:3] == [0, 0, 1], "сигнал пришёл снова и исполнен"
        assert len(calls) == 2


async def test_after_an_agent_restart_the_new_process_signals_arrive(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.link.on_connect(r.loop.connected)
        r.queue.signal(7, "sig_access_changed", json.dumps({"actor": "telegram:77"}))
        r.start()
        await until(lambda: r.forgot == ["telegram:77"] and len(r.queue.waits) >= 2)
        assert r.queue.waits[-1] == 7
        await r.agent.stop()
        with r.queue.cond:
            r.queue.signals.clear()                      # новый процесс агента: номера с 1
        r.queue.signal(1, "sig_access_changed", json.dumps({"actor": "telegram:78"}))
        await r.agent.start()
        await until(lambda: "telegram:78" in r.forgot)
        await asyncio.sleep(0)
        assert 0 in r.queue.waits[2:], "после привета номер — с нуля"

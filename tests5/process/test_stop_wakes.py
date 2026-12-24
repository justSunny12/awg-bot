"""Остановка процесса агента и вызов в полёте: остановка будит ожидание до срока, пул исполнителя после неё
без потоков, мост при закрытом цикле отказывает по шагу-страховке, а не по сроку вызова, выход процесса ждёт
потоки не дольше своего предела.

Цена ошибки: вызов, ждущий ответа бота до минуты, держит выход процесса — интерпретатор ждёт поток исполнителя,
и systemd добивает агента по сроку остановки юнита (обновление, откат и сторож висят до SIGKILL).
"""
from __future__ import annotations

import asyncio
import threading
import time

from awgbot.agent import main as agent_main
from awgbot.agent.kernel.wiring import Halt
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport import bridge as bridge_mod
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.workers import Workers

LIMIT_S = 5.0


def test_a_wake_registered_before_the_stop_is_called_by_it_and_one_after_it_at_once():
    halt, woke = Halt(), []
    halt.on(lambda: woke.append("before"))
    assert woke == [] and not halt.is_set()
    halt.set()
    halt.set()                                            # повтор — без второй побудки
    halt.on(lambda: woke.append("after"))
    assert halt.is_set() and woke == ["before", "after"]


async def test_after_the_stop_a_pool_call_waiting_for_its_term_ends_and_no_pool_thread_is_left():
    halt = Halt()
    woken = threading.Event()
    halt.on(woken.set)
    started = threading.Event()

    def waiting() -> str:
        started.set()
        woken.wait(600)                                   # ждёт «ответа» дольше любого предела остановки
        return "woken"

    workers = Workers({"cli": 1}, name="awgbot-stoptest")
    call = asyncio.ensure_future(workers.run("cli", waiting))
    await asyncio.to_thread(started.wait, LIMIT_S)
    began = time.monotonic()
    halt.set()
    assert await asyncio.wait_for(call, LIMIT_S) == "woken"
    workers.close()
    pool = [t for t in threading.enumerate() if t.name.startswith("awgbot-stoptest")]
    for thread in pool:
        await asyncio.to_thread(thread.join, LIMIT_S)
    assert time.monotonic() - began < LIMIT_S
    assert not [t.name for t in pool if t.is_alive()], "поток пула пережил остановку"


def test_the_exit_waits_for_a_stuck_thread_only_up_to_its_limit_and_names_it():
    release = threading.Event()
    stuck = threading.Thread(target=release.wait, name="DUMMY-stuck", daemon=False)
    stuck.start()
    try:
        began = time.monotonic()
        left = agent_main.unfinished(0.2)
        assert time.monotonic() - began < LIMIT_S
        assert "DUMMY-stuck" in left
    finally:
        release.set()
        stuck.join(LIMIT_S)
    assert not stuck.is_alive()


class _Never:
    """Соединение, чей вызов цикл так и не начнёт: цикл не идёт, а потом его закрывают."""

    async def _never(self) -> None:
        raise AssertionError("цикл начал вызов")

    def call(self, method: str, params: object = None, **kw: object):
        return self._never()


def test_a_call_waiting_on_a_loop_closed_under_it_is_unavailable_at_the_safety_step_not_at_its_term(monkeypatch):
    """Цикл закрыт, не начав вызова: исхода у вызова нет, и ждущего ловит шаг-страховка моста, а не срок вызова
    (шаг здесь короче — тест не ждёт его настоящих секунд)."""
    monkeypatch.setattr(bridge_mod, "CLOSED_STEP_S", 0.05)
    loop = asyncio.new_event_loop()
    bridge = Bridge(_Never(), loop, via="bot")           # type: ignore[arg-type]
    got: list[BaseException] = []

    def call() -> None:
        try:
            bridge.call("bot.identity", {}, dl=600_000)
        except RemoteError as e:
            got.append(e)

    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    while not loop._ready:                                # вызов поставлен в очередь цикла
        time.sleep(0.01)
    began = time.monotonic()
    loop.close()
    caller.join(LIMIT_S)
    assert not caller.is_alive() and time.monotonic() - began < LIMIT_S, "мост ждал свой срок при закрытом цикле"
    assert len(got) == 1 and isinstance(got[0], RemoteError)
    assert (got[0].name, got[0].data.get("why"), got[0].via) == ("unavailable", "closed", "bot")

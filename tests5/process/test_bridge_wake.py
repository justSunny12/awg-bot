"""Мост будит ждущий поток исходом вызова, а не шагом: в простое поток просит одно ожидание на шаг-страховку
(не короче 5 с) или до срока вызова; закрытое соединение и выход цикла (`asyncio.run`) будят его с первого же
ожидания; срок вызова держится точно, а не до границы шага.

Ожидания считает подставной `Future.result` потока вызова (срок каждого ожидания), а не часы теста.

Цена ошибки: бот в покое держит вечный вызов моста; ожидание шагами по 0,25 с будит процесс 345 600 раз в сутки.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from typing import Any, Coroutine

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport import bridge as bridge_mod
from awgbot.proto.transport.bridge import Bridge

VIA = "bot"
CALLER = "test-bridge-caller"          # поток вызова моста: ожидания считаются только у него
LIMIT_S = 10.0


class _Waits:
    """Ожидания исхода потоком вызова: срок каждого `Future.result` по порядку."""

    def __init__(self, monkeypatch: Any) -> None:
        self.asked: list[float | None] = []
        self.parked = threading.Event()
        real = concurrent.futures.Future.result
        waits = self

        def result(fut: concurrent.futures.Future[Any], timeout: float | None = None) -> Any:
            if threading.current_thread().name == CALLER:
                waits.asked.append(timeout)
                waits.parked.set()
            return real(fut, timeout)

        monkeypatch.setattr(concurrent.futures.Future, "result", result)


class _Held:
    """Соединение, чей вызов кончается, только когда тест закроет соединение: отказ `unavailable`, как у `Peer`,
    закрывшего соединение под ждущим вызовом."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.end = asyncio.Event()

    def call(self, method: str, params: Any = None, **kw: Any) -> Coroutine[Any, Any, Any]:
        return self._wait()

    async def _wait(self) -> Any:
        self.started.set()
        await self.end.wait()
        raise RemoteError("unavailable", {"why": "closed"}, via="agent")


def _calling(bridge: Bridge, dl: int) -> concurrent.futures.Future[Any]:
    """Вызов моста в своём потоке; исход — в будущем теста."""
    out: concurrent.futures.Future[Any] = concurrent.futures.Future()

    def run() -> None:
        try:
            out.set_result(bridge.call("bot.identity", {}, dl=dl))
        except BaseException as e:                     # noqa: BLE001 — исход вызова — в будущее теста
            out.set_exception(e)

    threading.Thread(target=run, name=CALLER, daemon=True).start()
    return out


def _refused(out: concurrent.futures.Future[Any]) -> RemoteError:
    e = out.exception(LIMIT_S)
    assert isinstance(e, RemoteError), f"мост ответил не отказом: {e!r}"
    return e


async def test_an_idle_call_waits_a_whole_safety_step_and_the_closed_connection_wakes_it_from_that_wait(monkeypatch):
    waits = _Waits(monkeypatch)
    peer = _Held()
    bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)  # type: ignore[arg-type]
    out = _calling(bridge, 600_000)
    assert await asyncio.to_thread(peer.started.wait, LIMIT_S), "цикл не начал вызов"
    assert await asyncio.to_thread(waits.parked.wait, LIMIT_S), "поток вызова не дошёл до ожидания"
    assert bridge_mod.CLOSED_STEP_S >= 5.0, "шаг-страховка моста чаще раза в 5 с"
    assert waits.asked == [bridge_mod.CLOSED_STEP_S], f"в простое мост ждёт шагами: {waits.asked}"
    peer.end.set()
    e = await asyncio.to_thread(_refused, out)
    assert (e.name, e.via, e.data.get("why")) == ("unavailable", VIA, "closed")
    assert waits.asked == [bridge_mod.CLOSED_STEP_S], f"закрытие разбудило не первое ожидание: {waits.asked}"


async def test_the_term_of_the_call_is_kept_exactly_and_not_rounded_to_a_step(monkeypatch):
    monkeypatch.setattr(bridge_mod, "SPARE_S", 0.0)               # срок моста — срок вызова, без запаса
    waits = _Waits(monkeypatch)
    peer = _Held()
    bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)  # type: ignore[arg-type]
    e = await asyncio.to_thread(_refused, _calling(bridge, 300))
    assert (e.name, e.via) == ("timeout", VIA)
    term = timeouts.call_ms(300) / 1000
    assert len(waits.asked) == 1 and waits.asked[0] is not None and waits.asked[0] <= term, \
        f"срок вызова ждали не одним ожиданием до срока: {waits.asked}"


def test_the_end_of_the_loop_under_a_waiting_call_wakes_it_from_its_first_wait(monkeypatch):
    """Выход `asyncio.run` (остановка процесса) отменяет задачу вызова — ждущий получает `unavailable` сразу, а не
    шагом-страховкой."""
    waits = _Waits(monkeypatch)
    peer = _Held()
    made: list[Bridge] = []
    ready, leave_now = threading.Event(), threading.Event()
    loops: list[asyncio.AbstractEventLoop] = []

    async def main() -> None:
        leave = asyncio.Event()
        loops.append(asyncio.get_running_loop())
        made.append(Bridge(peer, loops[0], via=VIA))  # type: ignore[arg-type]
        threading.Thread(target=lambda: (leave_now.wait(LIMIT_S), loops[0].call_soon_threadsafe(leave.set)),
                         daemon=True).start()
        ready.set()
        await leave.wait()

    runner = threading.Thread(target=asyncio.run, args=(main(),), daemon=True)
    runner.start()
    assert ready.wait(LIMIT_S), "цикл не встал"
    out = _calling(made[0], 600_000)
    assert peer.started.wait(LIMIT_S) and waits.parked.wait(LIMIT_S), "вызов не дошёл до ожидания"
    leave_now.set()
    e = _refused(out)
    runner.join(LIMIT_S)
    assert (e.name, e.via, e.data.get("why")) == ("unavailable", VIA, "closed")
    assert waits.asked == [bridge_mod.CLOSED_STEP_S], f"выход цикла разбудил не первое ожидание: {waits.asked}"

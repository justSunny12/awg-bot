"""Мост синхронного вызова над соединением, которое не отвечает: свой срок моста с отменой вызова в цикле, вызов,
отменённый в цикле, и цикл, закрытый до вызова. Вызов из потока без цикла событий — обычный путь моста.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any, Coroutine

from awgbot.proto.errors import RemoteError
from awgbot.proto.transport import bridge as bridge_mod
from awgbot.proto.transport.bridge import Bridge
from tests5.roles._make import LIMIT_S

VIA = "bot"


class Silent:
    """Соединение, чей вызов не кончается сам: ждёт, пока его не отменят."""

    def __init__(self) -> None:
        self.coros: list[Coroutine[Any, Any, Any]] = []
        self.task: asyncio.Task[Any] | None = None
        self.started = threading.Event()
        self.cancelled = threading.Event()

    def call(self, method: str, params: Any = None, **kw: Any) -> Coroutine[Any, Any, Any]:
        coro = self._wait()
        self.coros.append(coro)
        return coro

    async def _wait(self) -> Any:
        self.task = asyncio.current_task()
        self.started.set()
        try:
            await asyncio.sleep(LIMIT_S * 10)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        raise AssertionError("вызов не отменён")


async def until(fact: Any) -> None:
    for _ in range(int(LIMIT_S / 0.01)):
        if fact():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("факт не наступил")


def refusal(bridge: Bridge, dl: int | None) -> RemoteError:
    try:
        bridge.call("bot.identity", {}, dl=dl)
    except RemoteError as e:
        return e
    raise AssertionError("мост ответил, а ждали отказ")


async def test_past_its_own_limit_the_bridge_says_timeout_and_cancels_the_call(monkeypatch):
    monkeypatch.setattr(bridge_mod, "SPARE_S", 0.0)               # срок моста — срок вызова, без запаса
    peer = Silent()
    bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)  # type: ignore[arg-type]
    e = await asyncio.to_thread(refusal, bridge, 1)
    assert (e.name, e.via) == ("timeout", VIA)
    await until(peer.cancelled.is_set)


async def test_a_call_cancelled_in_the_loop_is_unavailable():
    peer = Silent()
    bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)  # type: ignore[arg-type]
    waiting = asyncio.ensure_future(asyncio.to_thread(refusal, bridge, None))
    await until(peer.started.is_set)
    assert peer.task is not None
    peer.task.cancel()
    e = await waiting
    assert (e.name, e.via, e.data.get("why")) == ("unavailable", VIA, "closed")


def test_a_closed_loop_is_unavailable_and_the_call_is_not_left_unawaited():
    loop = asyncio.new_event_loop()
    loop.close()
    peer = Silent()
    e = refusal(Bridge(peer, loop, via=VIA), None)  # type: ignore[arg-type]
    assert (e.name, e.via, e.data.get("why")) == ("unavailable", VIA, "closed")
    assert len(peer.coros) == 1 and peer.coros[0].cr_frame is None, "вызов не закрыт"
    assert not peer.started.is_set()

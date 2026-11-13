"""steps.py — шаги канала пары для действий модуля резерва агента (порт `pair_steps`).

Действие агента исполняется в потоке исполнителя, а канал пары — в цикле событий процесса: шаг
ставится в этот цикл, поток ждёт его итога (не дольше срока отправки с запасом). Цикла нет или он
закрыт, шаг позвали из самого цикла (ждать себя нельзя — шаг уходит задачей цикла), итог не пришёл
в срок — шага нет: «не ушло», как у отправки без сессии.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from .common import SEND_TIMEOUT

log = logging.getLogger(__name__)

WAIT_EXTRA = 15.0      # с сверх срока отправки: подъём слушателя, ожидание первого st сессии


class Steps:
    """Порт `pair_steps` пространства имён резерва `services` над модулем канала `link` (функции
    `pairlink`) в цикле `loop`."""

    def __init__(self, link: Any, services: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._link = link
        self._services = services
        self._loop = loop

    def _run(self, what: str, make: Callable[[], Awaitable[Any]], *, wait: bool = True) -> Any:
        loop = self._loop
        if loop.is_closed():
            return None
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None

        async def step() -> Any:
            return await make()
        if running is loop:
            loop.create_task(step())
            return None
        try:
            fut = asyncio.run_coroutine_threadsafe(step(), loop)
        except RuntimeError:                              # цикл закрылся между проверкой и постановкой
            return None
        if not wait:
            return True
        try:
            return fut.result(timeout=SEND_TIMEOUT + WAIT_EXTRA)
        except Exception as e:                            # noqa: BLE001 — срок или отказ шага: шага нет
            log.info("канал пары: %s — не сделано (%s)", what, e)
            return None

    def ensure(self) -> bool:
        async def up() -> bool:
            await self._link.ensure(self._services)
            return True
        return bool(self._run("подъём", up))

    def send(self, kind: str, body: dict[str, Any] | None, *, wait: bool) -> bool:
        return bool(self._run(f"слово «{kind}»", lambda: self._link.send(kind, body), wait=wait))

    def accepted(self) -> None:
        self._run("код верный", self._link.pair_accepted)

    def wrong(self, left: int) -> None:
        self._run("код не совпал", lambda: self._link.pair_wrong(left))

    def close(self, why: str, notify: bool) -> None:
        self._run(f"сопряжение закрыто ({why})", lambda: self._link.pair_close(why, notify=notify))

    def wake(self) -> None:
        loop = self._loop
        if not loop.is_closed():
            loop.call_soon_threadsafe(self._link.wake)

    def shutdown(self) -> None:
        self._run("стоп", self._link.shutdown)


__all__ = ["Steps"]

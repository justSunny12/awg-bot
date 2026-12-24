"""bridge.py — синхронный вызов из потока по соединению, которое живёт в цикле событий.

Исполнитель зовёт операции соседа синхронно из своих потоков (`Caller`), а соединение с соседом — асинхронный
`Peer` в цикле событий процесса. Мост отдаёт вызов циклу и ждёт ответа в своём потоке. Из потока самого цикла
ждать нельзя: цикл ждал бы ответа сам от себя, — такой вызов отвергается сразу, а не по сроку.

Ждущий поток будит сам исход вызова, шага у ожидания нет: ответ, отказ соединения (закрытое соединение отказывает
всем своим вызовам сразу — `unavailable`), отмена задачи вызова в цикле (выход `asyncio.run` отменяет задачи цикла
— `unavailable`). Без исхода остаётся только вызов, который цикл уже не исполнит: цикл закрыли, не начав его (или
не доведя), — о своём закрытии цикл не извещает никого. Его ловит редкий шаг-страховка `CLOSED_STEP_S`: ждущий
сверяется с циклом раз в шаг и отказывает `unavailable`, а не держит поток до срока вызова (у долгих вызовов — до
минут); в простое поток просыпается не чаще раза в шаг.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import time
from typing import Any, Final, Mapping, Sequence

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError, clip
from awgbot.proto.transport.base import BatchCall, Result
from awgbot.proto.transport.peer import Peer

# Соединение само отвечает `timeout` по сроку вызова; мост ждёт чуть дольше — на перескок между потоком и
# циклом, иначе он отказал бы раньше, чем соединение успело сказать, чем кончилось.
SPARE_S: Final = 2.0
CLOSED_STEP_S: Final = 5.0             # шаг-страховка на цикл, закрытый без исхода вызова (шапка модуля)


class Bridge:
    """`Caller` над `Peer` в цикле `loop`. `via` — имя части соседа в отказах: соединение, принятое сервером,
    его не знает."""

    def __init__(self, peer: Peer, loop: asyncio.AbstractEventLoop, *, via: str) -> None:
        self._peer: Final = peer
        self._loop: Final = loop
        self._via: Final = via

    @property
    def via(self) -> str:
        return self._via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = (),
             to: int | None = None) -> Result:
        """Любой отказ — `RemoteError` с `via` моста: соединение закрыто или цикл остановлен — `unavailable`,
        ответа нет за срок вызова с запасом — `timeout`. Из потока цикла соединения — `RuntimeError`. `to` —
        адресат запроса (`frame.Meta.to`)."""
        try:
            running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:                                     # поток без цикла событий — обычный случай
            running = None
        if running is self._loop:
            raise RuntimeError(f"{method}: синхронный вызов из цикла событий соединения ждал бы сам себя")
        coro = self._peer.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds, to=to)
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        except RuntimeError:                                     # цикл закрыт: соединения больше нет
            coro.close()
            raise RemoteError("unavailable", {"why": "closed"}, via=self._via) from None
        deadline = time.monotonic() + timeouts.call_ms(dl) / 1000 + SPARE_S
        try:
            while True:
                try:
                    # исход будит ожидание сразу; шаг кончается без исхода только у цикла, закрытого без него
                    return future.result(min(CLOSED_STEP_S, max(0.0, deadline - time.monotonic())))
                except concurrent.futures.TimeoutError:
                    pass
                if future.done():                                # ответ пришёл на границе шага: забрать его
                    continue
                if self._loop.is_closed():
                    future.cancel()
                    if inspect.getcoroutinestate(coro) == inspect.CORO_CREATED:
                        coro.close()                             # цикл его так и не начал
                    raise RemoteError("unavailable", {"why": "closed"}, via=self._via)
                if time.monotonic() >= deadline:
                    future.cancel()
                    raise RemoteError("timeout", {"op": clip(method)}, via=self._via)
        except concurrent.futures.CancelledError:                # цикл остановлен, не дождавшись ответа
            raise RemoteError("unavailable", {"why": "closed"}, via=self._via) from None
        except RemoteError as e:
            if e.via == self._via:
                raise
            raise RemoteError.of(e, self._via) from None

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                   dl: int | None = None) -> list[Any]:
        """Пачки у моста нет: соседу по нему идут одиночные вызовы портов."""
        raise TypeError("мост потока к соединению пачек не передаёт")


__all__ = ["Bridge", "CLOSED_STEP_S", "SPARE_S"]

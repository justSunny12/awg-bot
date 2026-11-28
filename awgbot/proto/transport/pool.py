"""pool.py — несколько соединений к одному соседу.

Синхронный клиент ведёт один вызов за раз, а вызывают соседа из нескольких
потоков: с одним соединением долгое действие задержало бы каждое чтение.
Вызов берёт свободное соединение, новое заводится, пока их меньше `size`;
все заняты — вызов ждёт в пределах своего срока и отказывает `busy`.
Закрытие пула закрывает свободные соединения, занятые — когда вызов их вернёт.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError, clip
from awgbot.proto.transport.base import Caller, Result


class Pool:
    def __init__(self, make: Callable[[], Caller], size: int, *, via: str) -> None:
        if size < 1:
            raise ValueError("в пуле нужно хотя бы одно соединение")
        self._make: Final = make
        self._via: Final = via
        self._slots: Final = threading.BoundedSemaphore(size)
        self._lock: Final = threading.Lock()
        self._free: list[Caller] = []
        self._closed = False

    @property
    def via(self) -> str:
        return self._via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        limit = timeouts.call_ms(dl) / 1000
        began = time.monotonic()
        if not self._slots.acquire(timeout=limit):
            raise RemoteError("busy", {"op": clip(method), "why": "pool"}, via=self._via)
        try:
            with self._lock:
                client = self._free.pop() if self._free else None
            if client is None:
                client = self._make()
            try:
                left = max(0.001, limit - (time.monotonic() - began))
                return client.call(method, params, actor=actor, idem=idem, dl=int(left * 1000) or 1, fds=fds)
            finally:
                with self._lock:
                    done = self._closed
                    if not done:
                        self._free.append(client)                # последним вернулось — первым возьмут: меньше простоявших
                if done:
                    _shut(client)
        finally:
            self._slots.release()

    def close(self) -> None:
        """Закрыть соединения пула. Вызов после закрытия не отвергается — идёт новым соединением и закрывает
        его за собой: поток, не дождавшийся остановки процесса, доделывает своё, а не падает."""
        with self._lock:
            self._closed = True
            free, self._free = self._free, []
        for client in free:
            _shut(client)


def _shut(client: Caller) -> None:
    shut = getattr(client, "close", None)                # закрытие — не часть договора вызывающей стороны
    if callable(shut):
        try:
            shut()
        except OSError:
            pass

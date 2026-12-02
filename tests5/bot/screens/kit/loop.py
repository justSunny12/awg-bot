"""Цикл событий в своём потоке: для слушателей, которые должны отвечать, пока поток, их позвавший, ждёт синхронно.

Стенд экранов зовёт процесс роли синхронно (канал управления), а роль в это время ходит к службе хоста мира; держи
мир слушатель службы хоста в цикле процесса тестов — ответ ждал бы конца того самого вызова. В процессе роли так же
живёт слушатель сокета агента: главный поток там исполняет вызовы мира.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any, Coroutine

LOOP_S = 30.0                        # предел провала: подъём или остановка слушателя в своём цикле


class Loop:
    def __init__(self, name: str) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, name=name, daemon=True)
        self._thread.start()

    def run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        """Сопрограмма в этом цикле; ответ — её исход (исключение — как есть)."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(LOOP_S)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(LOOP_S)
        self.loop.close()


__all__ = ["LOOP_S", "Loop"]

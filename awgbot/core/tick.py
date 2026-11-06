"""tick.py — такт core: сверка хоста с принятым состоянием.

Раз в минуту, без разброса по времени (это не сеть): ограждающие ресурсы,
которые кто-то снёс или поправил руками, core возвращает сам. Сверка идёт в
потоке — команды хоста цикл событий не держат; сбой одной сверки следующую не
отменяет.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable, Final

from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

PERIOD_S: Final = 60.0


async def run(check: Callable[[], None], stop: asyncio.Event, period: float = PERIOD_S) -> None:
    """Звать `check` каждые `period` секунд, пока не взведён `stop`."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), period)
            return
        except asyncio.TimeoutError:
            pass
        try:
            await asyncio.to_thread(check)
        except ApiError as e:                                    # отказ хоста — строкой, не трассой раз в минуту
            log.error("такт сверки: отказ (%s %r)", e.name, e.data)
        except Exception:                                        # noqa: BLE001 — такт живёт дальше
            log.exception("такт сверки: сбой")

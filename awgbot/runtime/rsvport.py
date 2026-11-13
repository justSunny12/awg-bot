"""rsvport.py — исполнитель действий резерва для операций модуля резерва агента (порт сборки
`reserve.ops.Exec`): кортежи действий тел — прежнему исполнителю (`rsvactions.run`), слово «пиши
снова» гостевому экземпляру и просьба гостя о возврате — локальным каналом (`pairlink.guestctl`).

Операция агента идёт в потоке исполнителя договора, а исполнитель кортежей и локальный канал живут
на цикле событий процесса бота: поток ставит корутину на этот цикл и ждёт итога (не дольше
`WAIT_S`) — как прежний обработчик кнопки ждал действий, прежде чем перерисовать экран. Цикл —
тот, на котором поднят локальный канал (у гостевого экземпляра исполнитель кортежей сборкой не
ставится), иначе — цикл исполнителя кортежей, который ставит сборка процесса. Цикла нет (сборка без
процесса бота, обработчик в тесте без сборки процесса) — корутина идёт своим циклом в отдельном
потоке: заглушкам канала и исполнителя всё равно, на каком цикле их зовут, а настоящих там нет.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from typing import Any, Callable, Coroutine, Mapping, Sequence, TypeVar

log = logging.getLogger(__name__)

WAIT_S = 50.0           # с — действия резерва после кнопки: слово паре (до 30 с), забрать канал бота
T = TypeVar("T")


def _loop_of(obj: Any) -> asyncio.AbstractEventLoop | None:
    """Цикл, на котором объект локального канала поднят: у слушателя — его сервер сокета, у клиента —
    задача подключения (у заглушек их нет); иначе — цикл исполнителя кортежей."""
    from awgbot.runtime import rsvactions
    for inner in (getattr(obj, "_server", None), getattr(obj, "_task", None)):
        get = getattr(inner, "get_loop", None)
        if callable(get):
            found: asyncio.AbstractEventLoop = get()
            return found
    return rsvactions.loop()


Make = Callable[[], Coroutine[Any, Any, T]]


def _own_thread(make: Make[T], timeout: float) -> T:
    async def go() -> T:
        return await make()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="rsvport")
    try:
        return pool.submit(asyncio.run, go()).result(timeout)
    finally:
        pool.shutdown(wait=False)                         # не дождались — поток доработает сам


def _wait(make: Make[T], loop: asyncio.AbstractEventLoop | None, fallback: T, what: str) -> T:
    """Итог корутины `make()` на цикле `loop`; не дождались за `WAIT_S` — `fallback` (корутина
    доработает сама). С самого цикла ждать себя нельзя — корутина задачей, ответ `fallback`."""
    if loop is None or loop.is_closed():
        try:
            return _own_thread(make, WAIT_S)
        except concurrent.futures.TimeoutError:
            log.warning("резерв: %s — нет итога за %d с", what, int(WAIT_S))
            return fallback
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        loop.create_task(make())
        return fallback
    fut = asyncio.run_coroutine_threadsafe(make(), loop)
    try:
        return fut.result(WAIT_S)
    except concurrent.futures.TimeoutError:
        log.warning("резерв: %s — нет итога за %d с, доработает само", what, int(WAIT_S))
        return fallback


class Port:
    """`reserve.ops.Exec` над исполнителем кортежей и локальным каналом этого процесса."""

    def run(self, actions: Sequence[Any]) -> None:
        from awgbot.runtime import rsvactions
        _wait(lambda: rsvactions.run(list(actions)), rsvactions.loop(), None, "действия кнопки")

    def guest_link(self) -> bool:
        from awgbot.runtime.pairlink import guestctl
        srv = guestctl.server()
        return srv is not None and bool(srv.connected())

    def rearm(self, word: Mapping[str, Any]) -> Mapping[str, Any] | None:
        from awgbot.runtime.pairlink import guestctl
        srv = guestctl.server()
        if srv is None:
            return None
        got: Mapping[str, Any] | None = _wait(lambda: srv.rearm(dict(word)), _loop_of(srv), None,
                                              "возврат записи гостю")
        return got

    def back_req(self) -> bool:
        from awgbot.runtime.pairlink import guestctl
        c = guestctl.client()
        if c is None:
            return False
        return bool(_wait(lambda: c.send("back_req"), _loop_of(c), False, "просьба о возврате"))


__all__ = ["WAIT_S", "Port"]

"""base.py — общее у транспортов: вызывающая сторона и соединение.

`Caller` — синхронный вызов операции соседа (код агента синхронный и идёт в
потоках); `Peer` — асинхронное симметричное соединение: обе стороны могут
спрашивать по одному каналу (бот зовёт агента, агент — бота).

Правила соединения, которые держат исполнителя на ногах при неисправном или
взломанном соседе:
- неотвеченных запросов на соединение — не больше `MAX_PENDING`; сверх того
  сосед нарушил договор, соединение закрывается;
- вызов сверх доли потоков своего класса не ждёт, а получает `busy`;
- извещения исполняются по одному, в порядке прихода; очередь ограничена;
- запись одного сообщения ограничена по времени: сосед не читает — закрыто;
- дескрипторы, которые не удалось отнести к сообщению, закрывают соединение.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any, Awaitable, Callable, Final, Mapping, Protocol, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request, Response
from awgbot.proto.transport.fds import close_all
from awgbot.proto.workers import Workers

log = logging.getLogger("awgbot.proto")

Result = tuple[Any, list[int]]          # ответ провода и дескрипторы при нём
BatchCall = tuple[str, Mapping[str, Any]]

MAX_PENDING: Final = 64                 # неотвеченных запросов на соединение
MAX_NOTICES: Final = 256                # извещений в очереди соединения
_YIELD_EVERY: Final = 32                # строк подряд без уступки циклу событий


class Caller(Protocol):
    """Синхронный вызов операции: аргументы и ответ — в форме провода."""

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result: ...


class Link(Protocol):
    """Канал строк с приложенными дескрипторами."""

    async def read(self) -> bytes | None:
        """Следующая строка без перевода; `None` — канал закрыт."""
    def take_fds(self, n: int) -> list[int]:
        """Снять `n` пришедших дескрипторов; меньше — отказ `frame`, ничего не сняв."""
    def pending_fds(self) -> int:
        """Сколько пришедших дескрипторов ещё никем не снято."""
    def drop_fds(self) -> None:
        """Закрыть все пришедшие и не снятые дескрипторы."""
    async def write(self, line: bytes, fds: Sequence[int] = ()) -> None: ...
    def close(self) -> None: ...


class Peer:
    """Соединение: читает строки, раздаёт ответы ждущим вызовам, входящие
    запросы отдаёт своему диспетчеру (если он есть)."""

    def __init__(self, link: Link, *, part: str, dispatcher: Dispatcher | None = None,
                 workers: Workers | None = None, session: Session | None = None,
                 on_notify: Callable[[Request], Awaitable[None]] | None = None) -> None:
        """`dispatcher` и `workers` — свои операции, которые вправе звать сосед
        (класс соседа — в `session`). `on_notify` — извещения, которым в
        диспетчере операции нет (события, факты)."""
        if dispatcher is not None and (workers is None or session is None):
            raise TypeError("диспетчеру соединения нужны потоки и сессия с классом соседа")
        self._link: Final = link
        self._part: Final = part
        self._dispatcher: Final = dispatcher
        self._workers: Final = workers
        self._session: Final = session if session is not None else Session("peer")
        self._on_notify: Final = on_notify
        self._ids: Final = itertools.count(1)
        self._waiting: dict[int, asyncio.Future[tuple[Response, list[int]]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._notices: asyncio.Queue[tuple[Request, list[int]]] = asyncio.Queue(MAX_NOTICES)
        self._notifier: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def session(self) -> Session:
        return self._session

    @property
    def closed(self) -> bool:
        return self._closed

    # ── чтение ───────────────────────────────────────────────────────────────
    async def serve(self) -> None:
        """Читать до закрытия канала. Ждущие вызовы получают `unavailable`."""
        self._notifier = asyncio.ensure_future(self._notify_loop())
        seen = 0
        try:
            while True:
                line = await self._link.read()
                if line is None:
                    return
                seen += 1
                if seen % _YIELD_EVERY == 0:
                    await asyncio.sleep(0)                       # поток строк не занимает цикл целиком
                try:
                    msg = frame.parse(line)
                except ApiError as e:
                    await self._send(Response(e.ident, error=e))
                    if e.name == "limit" or self._link.pending_fds():
                        return                                   # чьи это дескрипторы — уже не узнать
                    continue
                if not await self._accept(msg):
                    return
        except ApiError as e:                                    # потолок строки или очереди дескрипторов
            log.warning("соединение %s закрыто: %s %r", self._session.client, e.name, e.data)
            await self._send(Response(None, error=e))
        except OSError as e:
            log.info("соединение %s закрыто: %s", self._session.client, e)
        finally:
            self._shutdown()

    async def _accept(self, msg: frame.Message | list[frame.Message]) -> bool:
        """Принять сообщение; `False` — сосед нарушил договор, соединение закрыть."""
        if isinstance(msg, list):
            if all(isinstance(m, Response) for m in msg):
                for m in msg:
                    if isinstance(m, Response):
                        self._answer(m)
                return True
            requests = [m for m in msg if isinstance(m, Request)]
            if len(requests) != len(msg):
                self._link.drop_fds()
                await self._send(Response(None, error=ApiError("frame", {"why": "запросы и ответы в одной пачке"})))
                return True
            if any(r.meta.fds for r in requests):
                self._link.drop_fds()
            return self._spawn(self._serve_batch(requests))
        if isinstance(msg, Response):
            self._answer(msg)
            return True
        try:
            fds = self._link.take_fds(msg.meta.fds)
        except ApiError as e:
            self._link.drop_fds()                                # заявлено больше, чем пришло: пришедшие — долой
            await self._send(Response(msg.id, error=e))
            return True
        if msg.id is None:
            try:
                self._notices.put_nowait((msg, fds))
            except asyncio.QueueFull:
                close_all(fds)
                log.warning("соединение %s: очередь извещений переполнена — закрыто", self._session.client)
                await self._send(Response(None, error=ApiError("limit", {"why": "извещений больше потолка",
                                                                         "max": MAX_NOTICES})))
                return False
            return True
        return self._spawn(self._serve_one(msg, fds), fds)

    def _answer(self, resp: Response) -> None:
        waiter = self._waiting.pop(resp.id, None) if resp.id is not None else None
        try:
            fds = self._link.take_fds(resp.fds)
        except ApiError as e:
            self._link.drop_fds()
            if waiter is not None and not waiter.done():
                waiter.set_exception(e)
            return
        if waiter is None or waiter.done():
            close_all(fds)                                       # ответ, которого уже не ждут
            return
        waiter.set_result((resp, fds))

    def _spawn(self, coro: Awaitable[None], fds: Sequence[int] = ()) -> bool:
        if len(self._tasks) >= MAX_PENDING:
            close_all(fds)
            if asyncio.iscoroutine(coro):
                coro.close()
            log.warning("соединение %s: неотвеченных запросов больше %d — закрыто", self._session.client, MAX_PENDING)
            return False
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return True

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("соединение %s: сбой обработки запроса", self._session.client, exc_info=task.exception())

    async def _serve_one(self, req: Request, fds: list[int]) -> None:
        if self._dispatcher is None or self._workers is None:
            close_all(fds)
            await self._send(Response(req.id, error=ApiError("unknown_op", {"op": req.method})))
            return
        try:
            resp, out_fds = await self._workers.run(self._session.client, self._dispatcher.handle,
                                                    self._session, req, fds)
        except ApiError as e:                                    # доля потоков класса занята
            close_all(fds)
            await self._send(Response(req.id, error=e))
            return
        try:
            if resp is not None:
                await self._send(resp, out_fds)
        finally:
            close_all(out_fds)                                   # владение ушло с сообщением — или отдать некому
        if req.method == "hello" and resp is not None and resp.error is not None and resp.error.name == "version":
            self._shutdown()                                     # части разных поставок: сессии нет

    async def _serve_batch(self, reqs: list[Request]) -> None:
        def refuse(error: ApiError) -> list[Response]:
            return [Response(r.id, error=ApiError(error.name, error.data)) for r in reqs if r.id is not None]

        if self._dispatcher is None or self._workers is None:
            out = [Response(r.id, error=ApiError("unknown_op", {"op": r.method})) for r in reqs if r.id is not None]
        else:
            try:
                out = await self._workers.run(self._session.client, self._dispatcher.handle_batch,
                                              self._session, reqs)
            except ApiError as e:
                out = refuse(e)
        if not out:
            return
        try:
            line = frame.dump([r.to_wire() for r in out])
        except ApiError as e:                                    # ответы вместе не поместились в строку
            line = frame.dump([r.to_wire() for r in refuse(e)])
        await self._write(line)

    async def _notify_loop(self) -> None:
        """Извещения — по одному, в порядке прихода."""
        while True:
            req, fds = await self._notices.get()
            try:
                if (self._dispatcher is not None and self._workers is not None
                        and req.method in self._dispatcher.ops):
                    await self._run_notice(req, fds)
                else:
                    close_all(fds)
                    if self._on_notify is not None:
                        await self._on_notify(req)
            except asyncio.CancelledError:
                raise
            except Exception:                                    # noqa: BLE001 — извещению некому ответить
                log.exception("соединение %s: извещение %s не обработано", self._session.client, req.method)

    async def _run_notice(self, req: Request, fds: list[int]) -> None:
        assert self._dispatcher is not None and self._workers is not None
        for _ in range(200):                                     # доля потоков занята — подождать своей очереди
            try:
                await self._workers.run(self._session.client, self._dispatcher.handle, self._session, req, fds)
                return
            except ApiError as e:
                if e.name != "busy":
                    break
                await asyncio.sleep(0.05)
        close_all(fds)
        log.warning("соединение %s: извещение %s не исполнено — исполнитель занят", self._session.client, req.method)

    # ── запись ───────────────────────────────────────────────────────────────
    async def _send(self, resp: Response, fds: Sequence[int] = ()) -> None:
        try:
            line = frame.dump(resp.to_wire())
        except ApiError as e:                                    # ответ не поместился в строку
            line = frame.dump(Response(resp.id, error=e).to_wire())
            fds = ()
        await self._write(line, fds)

    async def _write(self, line: bytes, fds: Sequence[int] = ()) -> None:
        if self._closed:
            return
        try:
            await self._link.write(line, fds)
        except OSError as e:
            log.info("соединение %s: запись не удалась: %s", self._session.client, e)
            self._shutdown()

    # ── свои вызовы ──────────────────────────────────────────────────────────
    async def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                   idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        """Вызвать операцию соседа. Отказ — `ApiError`; сосед пропал — `unavailable`;
        не ответил за потолок (запись в счёт) — `timeout`."""
        if self._closed:
            raise ApiError("unavailable", {"why": "соединение закрыто"})
        ident = next(self._ids)
        limit = timeouts.call_ms(dl)
        meta = Meta(actor, idem, limit, reqlog.origin(self._part, ident), len(fds)).checked()
        line = frame.dump(Request(method, dict(params or {}), meta, ident).to_wire())
        waiter: asyncio.Future[tuple[Response, list[int]]] = asyncio.get_running_loop().create_future()
        self._waiting[ident] = waiter
        try:
            async with asyncio.timeout(limit / 1000 + 1.0):
                try:
                    await self._link.write(line, fds)
                except OSError as e:
                    self._shutdown()
                    raise ApiError("unavailable", {"why": str(e)[:200]}) from None
                resp, got = await waiter
        except TimeoutError:
            raise ApiError("timeout", {"op": method, "ms": limit}) from None
        finally:
            self._waiting.pop(ident, None)
        if resp.error is not None:
            close_all(got)
            raise resp.error
        return resp.result, got

    async def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                         dl: int | None = None) -> list[Any]:
        """Пачка вызовов одной строкой (экрану — несколько чтений одним обходом).
        Ответы — в порядке запросов; на месте отказанного — его `ApiError`."""
        if self._closed:
            raise ApiError("unavailable", {"why": "соединение закрыто"})
        if not 0 < len(calls) <= frame.MAX_BATCH:
            raise ApiError("limit", {"why": "размер пачки", "max": frame.MAX_BATCH})
        limit = timeouts.call_ms(dl)
        loop = asyncio.get_running_loop()
        idents: list[int] = []
        wire: list[dict[str, Any]] = []
        waiters: list[asyncio.Future[tuple[Response, list[int]]]] = []
        for method, params in calls:
            ident = next(self._ids)
            meta = Meta(actor, None, limit, reqlog.origin(self._part, ident), 0).checked()
            wire.append(Request(method, dict(params), meta, ident).to_wire())
            idents.append(ident)
            waiters.append(loop.create_future())
            self._waiting[ident] = waiters[-1]
        try:
            line = frame.dump(wire)
            async with asyncio.timeout(limit / 1000 + 1.0):
                try:
                    await self._link.write(line)
                except OSError as e:
                    self._shutdown()
                    raise ApiError("unavailable", {"why": str(e)[:200]}) from None
                done = await asyncio.gather(*waiters, return_exceptions=True)
        except TimeoutError:
            raise ApiError("timeout", {"op": "batch", "ms": limit}) from None
        finally:
            for ident, waiter in zip(idents, waiters):
                self._waiting.pop(ident, None)
                if not waiter.done():
                    waiter.cancel()
        out: list[Any] = []
        for item in done:
            if isinstance(item, BaseException):
                out.append(item if isinstance(item, ApiError) else ApiError("unavailable", {"why": str(item)[:200]}))
            else:
                resp, got = item
                close_all(got)
                out.append(resp.error if resp.error is not None else resp.result)
        return out

    async def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        """Извещение: ответа не ждут."""
        await self._write(frame.dump(Request(method, dict(params or {})).to_wire()))

    async def hello(self, *, role: str = "", adapter: str = "") -> hello.Welcome:
        """Привет — первым запросом; `version` — версии или отпечатки разошлись."""
        wire, _ = await self.call("hello", hello.request_params(self._part, role=role, adapter=adapter),
                                  dl=int(timeouts.LOCAL_HELLO * 1000))
        return hello.welcome_of(wire)

    # ── закрытие ─────────────────────────────────────────────────────────────
    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._link.close()
        if self._notifier is not None:
            self._notifier.cancel()
        while not self._notices.empty():
            close_all(self._notices.get_nowait()[1])
        for waiter in list(self._waiting.values()):
            if not waiter.done():
                waiter.set_exception(ApiError("unavailable", {"why": "соединение закрыто"}))
                waiter.add_done_callback(_retrieved)
        self._waiting.clear()

    async def aclose(self, *, wait: float = 2.0) -> None:
        """Закрыть. Запросы, уже отданные потокам, не отменяются — их дожидаются
        до `wait` секунд: действие доводится до конца, а итог (и дескриптор при
        нём) закрывается обработчиком, а не теряется."""
        self._shutdown()
        if self._notifier is not None:
            await asyncio.gather(self._notifier, return_exceptions=True)
        if self._tasks and wait > 0:
            await asyncio.wait(list(self._tasks), timeout=wait)


def _retrieved(waiter: "asyncio.Future[Any]") -> None:
    """Отказ ждущему при закрытии: его может уже никто не ждать — исключение считается прочитанным."""
    if not waiter.cancelled():
        waiter.exception()

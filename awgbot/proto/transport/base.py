"""base.py — общее у транспортов: вызывающая сторона и соединение.

`Caller` — синхронный вызов операции соседа (код агента синхронный и идёт
через `asyncio.to_thread`); `Peer` — асинхронное симметричное соединение: обе
стороны могут спрашивать по одному каналу (бот зовёт агента, агент — бота).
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

log = logging.getLogger("awgbot.proto")

Result = tuple[Any, list[int]]          # ответ провода и дескрипторы при нём


class Caller(Protocol):
    """Синхронный вызов операции: аргументы и ответ — в форме провода."""

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result: ...


class Link(Protocol):
    """Канал строк с приложенными дескрипторами."""

    async def read(self) -> bytes | None:
        """Следующая строка без перевода; `None` — канал закрыт."""
    def take_fds(self, n: int) -> list[int]:
        """Снять `n` дескрипторов, пришедших с последней строкой."""
    async def write(self, line: bytes, fds: Sequence[int] = ()) -> None: ...
    def close(self) -> None: ...


class Peer:
    """Соединение: читает строки, раздаёт ответы ждущим вызовам, входящие
    запросы отдаёт своему диспетчеру (если он есть)."""

    def __init__(self, link: Link, *, part: str, dispatcher: Dispatcher | None = None,
                 session: Session | None = None,
                 on_notify: Callable[[Request], Awaitable[None]] | None = None, parallel: int = 16) -> None:
        self._link: Final = link
        self._part: Final = part
        self._dispatcher: Final = dispatcher
        self._session: Final = session if session is not None else Session("peer")
        self._on_notify: Final = on_notify
        self._gate: Final = asyncio.Semaphore(parallel)
        self._ids: Final = itertools.count(1)
        self._waiting: dict[int, asyncio.Future[tuple[Response, list[int]]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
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
        try:
            while True:
                line = await self._link.read()
                if line is None:
                    return
                try:
                    msg = frame.parse(line)
                except ApiError as e:
                    await self._send(Response(None, error=e))
                    if e.name == "limit":
                        return
                    continue
                if isinstance(msg, list):
                    self._drop_fds(sum(m.meta.fds if isinstance(m, Request) else m.fds for m in msg))
                    if not all(isinstance(m, Request) for m in msg):
                        await self._send(Response(None, error=ApiError("frame", {"why": "ответ в пачке"})))
                        continue
                    self._spawn(self._serve_batch([m for m in msg if isinstance(m, Request)]))
                elif isinstance(msg, Response):
                    self._answer(msg)
                else:
                    try:
                        fds = self._link.take_fds(msg.meta.fds)
                    except ApiError as e:
                        self._drop_fds(msg.meta.fds)             # заявлено больше, чем пришло: пришедшие — долой
                        await self._send(Response(msg.id, error=e))
                        continue
                    self._spawn(self._serve_one(msg, fds))
        except ApiError as e:                                    # потолок строки или очереди дескрипторов
            log.warning("соединение %s закрыто: %s %r", self._session.client, e.name, e.data)
            await self._send(Response(None, error=e))
        except OSError as e:
            log.info("соединение %s закрыто: %s", self._session.client, e)
        finally:
            self._shutdown()

    def _drop_fds(self, declared: int) -> None:
        """Дескрипторы, которые сообщение заявило, а взять их некому (пачка,
        нехватка): снять с очереди и закрыть, чтобы они не достались следующему."""
        while declared > 0:
            try:
                close_all(self._link.take_fds(1))
            except ApiError:
                return
            declared -= 1

    def _answer(self, resp: Response) -> None:
        try:
            fds = self._link.take_fds(resp.fds)
        except ApiError:
            fds = []
        waiter = self._waiting.pop(resp.id, None) if resp.id is not None else None
        if waiter is None or waiter.done():
            close_all(fds)                                       # ответ, которого уже не ждут
            return
        waiter.set_result((resp, fds))

    def _spawn(self, coro: Awaitable[None]) -> None:
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _serve_one(self, req: Request, fds: list[int]) -> None:
        if self._dispatcher is None:
            close_all(fds)
            if req.id is None and self._on_notify is not None:
                await self._on_notify(req)
            elif req.id is not None:
                await self._send(Response(req.id, error=ApiError("unknown_op", {"op": req.method})))
            return
        async with self._gate:
            resp, out_fds = await asyncio.to_thread(self._dispatcher.handle, self._session, req, fds)
        if resp is not None:
            await self._send(resp, out_fds)
        close_all(out_fds)                                       # владение ушло с сообщением
        if req.method == "hello" and resp is not None and resp.error is not None and resp.error.name == "version":
            self._shutdown()                                     # части разных поставок: сессии нет

    async def _serve_batch(self, reqs: list[Request]) -> None:
        if self._dispatcher is None:
            out = [Response(r.id, error=ApiError("unknown_op", {"op": r.method})) for r in reqs if r.id is not None]
        else:
            async with self._gate:
                out = await asyncio.to_thread(self._dispatcher.handle_batch, self._session, reqs)
        if out:
            await self._write(frame.dump([r.to_wire() for r in out]))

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
        """Вызвать операцию соседа. Отказ — `ApiError`; сосед пропал — `unavailable`."""
        if self._closed:
            raise ApiError("unavailable", {"why": "соединение закрыто"})
        ident = next(self._ids)
        limit = timeouts.call_ms(dl)
        meta = Meta(actor, idem, limit, reqlog.origin(self._part, ident), len(fds))
        line = frame.dump(Request(method, dict(params or {}), meta, ident).to_wire())
        waiter: asyncio.Future[tuple[Response, list[int]]] = asyncio.get_running_loop().create_future()
        self._waiting[ident] = waiter
        try:
            await self._link.write(line, fds)
        except OSError as e:
            self._waiting.pop(ident, None)
            self._shutdown()
            raise ApiError("unavailable", {"why": str(e)[:200]}) from None
        try:
            resp, got = await asyncio.wait_for(waiter, limit / 1000 + 1.0)
        except asyncio.TimeoutError:
            self._waiting.pop(ident, None)
            raise ApiError("timeout", {"op": method, "ms": limit}) from None
        if resp.error is not None:
            close_all(got)
            raise resp.error
        return resp.result, got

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
        for waiter in self._waiting.values():
            if not waiter.done():
                waiter.set_exception(ApiError("unavailable", {"why": "соединение закрыто"}))
        self._waiting.clear()

    async def aclose(self) -> None:
        self._shutdown()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

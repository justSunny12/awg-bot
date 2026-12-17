"""outgoing.py — свои вызовы соседа по соединению: номера, ждущие ответа, сроки.

Соединение (`peer.py`) читает строки и отдаёт сюда ответы; отсюда уходят
запросы, пачки и извещения. Любой отказ вызова — `RemoteError` с именем части
соседа: сосед отказал — с его кодом; пропал — `unavailable`; не ответил за
потолок (запись в счёт) — `timeout`. Что сосед заведомо не примет, отвергается
до отправки.
"""
from __future__ import annotations

import asyncio
import itertools
from typing import Any, Awaitable, Callable, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame
from awgbot.proto.errors import ApiError, RemoteError, clip
from awgbot.proto.frame import Meta, Request, Response
from awgbot.proto.transport.base import BatchCall, Link, Result, as_remote, check_outgoing
from awgbot.proto.transport.fds import close_all

Waiter = asyncio.Future[tuple[Response, list[int]]]


class Outgoing:
    """Исходящая сторона соединения."""

    def __init__(self, link: Link, *, part: str, via: Callable[[], str], closed: Callable[[], bool],
                 shut: Callable[[], None], write: Callable[[bytes], Awaitable[None]]) -> None:
        """`via` — имя части соседа для отказов; `closed` и `shut` — состояние и
        закрытие соединения; `write` — запись строки без дескрипторов в счёт
        соединения (извещения)."""
        self._link: Final = link
        self._part: Final = part
        self._via: Final = via
        self._closed: Final = closed
        self._shut: Final = shut
        self._write: Final = write
        self._ids: Final = itertools.count(1)
        self._waiting: dict[int, Waiter] = {}

    # ── ответы от чтения ─────────────────────────────────────────────────────
    def answer(self, resp: Response) -> None:
        """Ответ соседа — ждущему вызову; дескрипторы при нём снимаются ровно в
        заявленном числе. Заявлено больше, чем пришло, — поток дескрипторов
        разошёлся со строками: соединение закрывается."""
        waiter = self._waiting.pop(resp.id, None) if resp.id is not None else None
        try:
            fds = self._link.take_fds(resp.fds)
        except ApiError as e:
            self._link.drop_fds()
            if waiter is not None and not waiter.done():
                waiter.set_exception(e)
                waiter.add_done_callback(_retrieved)
            self._shut()
            return
        if waiter is None or waiter.done():
            close_all(fds)                                       # ответ, которого уже не ждут
            return
        waiter.set_result((resp, fds))

    def refuse(self, ident: int, error: ApiError) -> None:
        """Негодный элемент пачки ответов под читаемым номером — отказ ждущему."""
        waiter = self._waiting.pop(ident, None)
        if waiter is not None and not waiter.done():
            waiter.set_exception(error)
            waiter.add_done_callback(_retrieved)

    def fail_all(self) -> None:
        """Соединение закрыто: все ждущие получают `unavailable`."""
        for waiter in list(self._waiting.values()):
            if not waiter.done():
                waiter.set_exception(ApiError("unavailable", {"why": "closed"}))
                waiter.add_done_callback(_retrieved)
        self._waiting.clear()

    # ── вызовы ───────────────────────────────────────────────────────────────
    async def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                   idem: str | None = None, dl: int | None = None, fds: Sequence[int] = (),
                   to: int | None = None) -> Result:
        try:
            return await self._call(method, params, actor, idem, dl, fds, to)
        except ApiError as e:
            raise as_remote(e, self._via()) from None

    async def _call(self, method: str, params: Mapping[str, Any] | None, actor: str | None,
                    idem: str | None, dl: int | None, fds: Sequence[int], to: int | None = None) -> Result:
        if self._closed():
            raise ApiError("unavailable", {"why": "closed"})
        check_outgoing(method, fds, self._via())
        ident = next(self._ids)
        limit = timeouts.call_ms(dl)
        meta = Meta(actor, idem, limit, reqlog.origin(self._part, ident), len(fds), to).checked()
        line = frame.dump(Request(method, dict(params or {}), meta, ident).to_wire())
        waiter: Waiter = asyncio.get_running_loop().create_future()
        self._waiting[ident] = waiter
        delivered = False
        try:
            async with asyncio.timeout(limit / 1000 + 1.0):
                await self._send(line, fds)
                resp, got = await waiter
                delivered = True
        except TimeoutError:
            raise ApiError("timeout", {"op": clip(method), "ms": limit}) from None
        finally:
            self._waiting.pop(ident, None)
            if not delivered:
                _spoil(waiter)                                   # ответ пришёл в тот же миг, что срок или отмена
        if resp.error is not None:
            close_all(got)
            raise resp.error
        return resp.result, got

    async def _send(self, line: bytes, fds: Sequence[int] = ()) -> None:
        try:
            await self._link.write(line, fds)
        except OSError as e:
            self._shut()
            raise ApiError("unavailable", {"why": "write", "os": str(e)[:120]}) from None

    async def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                         dl: int | None = None, to: int | None = None) -> list[Any]:
        try:
            return await self._call_batch(calls, actor, dl, to)
        except ApiError as e:
            raise as_remote(e, self._via()) from None

    async def _call_batch(self, calls: Sequence[BatchCall], actor: str | None, dl: int | None,
                          to: int | None = None) -> list[Any]:
        if self._closed():
            raise ApiError("unavailable", {"why": "closed"})
        if not 0 < len(calls) <= frame.MAX_BATCH:
            raise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})
        limit = timeouts.call_ms(dl)
        loop = asyncio.get_running_loop()
        idents: list[int] = []
        wire: list[dict[str, Any]] = []
        for method, params in calls:
            check_outgoing(method, (), self._via())
            ident = next(self._ids)
            meta = Meta(actor, None, limit, reqlog.origin(self._part, ident), 0, to).checked()
            wire.append(Request(method, dict(params), meta, ident).to_wire())
            idents.append(ident)
        line = frame.dump(wire)
        waiters: list[Waiter] = [loop.create_future() for _ in idents]
        self._waiting.update(zip(idents, waiters))
        delivered = False
        try:
            async with asyncio.timeout(limit / 1000 + 1.0):
                await self._send(line)
                done = await asyncio.gather(*waiters, return_exceptions=True)
                delivered = True
        except TimeoutError:
            raise ApiError("timeout", {"op": "batch", "ms": limit}) from None
        finally:
            for ident, waiter in zip(idents, waiters):
                self._waiting.pop(ident, None)
                if not delivered:
                    _spoil(waiter)
        out: list[Any] = []
        for item in done:
            if isinstance(item, ApiError):
                out.append(as_remote(item, self._via()))
            elif isinstance(item, BaseException):
                out.append(RemoteError("unavailable", {"why": "closed"}, via=self._via()))
            else:
                resp, got = item
                close_all(got)
                out.append(as_remote(resp.error, self._via()) if resp.error is not None else resp.result)
        return out

    async def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        try:
            check_outgoing(method, (), self._via())
            line = frame.dump(Request(method, dict(params or {})).to_wire())
        except ApiError as e:
            raise as_remote(e, self._via()) from None
        await self._write(line)


def _spoil(waiter: Waiter) -> None:
    """Вызывающий ушёл, не получив итога: дескрипторы пришедшего ответа закрыть."""
    if not waiter.done():
        waiter.cancel()
    elif not waiter.cancelled() and waiter.exception() is None:
        close_all(waiter.result()[1])


def _retrieved(waiter: "asyncio.Future[Any]") -> None:
    """Отказ ждущему: его может уже никто не ждать — исключение считается прочитанным."""
    if not waiter.cancelled():
        waiter.exception()

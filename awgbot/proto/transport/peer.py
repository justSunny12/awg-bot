"""peer.py — соединение: асинхронное и симметричное.

Обе стороны могут спрашивать по одному каналу: бот зовёт агента, агент —
бота. Соединение читает строки, раздаёт ответы ждущим вызовам, а входящие
запросы отдаёт своему диспетчеру.

Правила соединения, которые держат исполнителя на ногах при неисправном или
взломанном соседе:
- до привета принимается только привет;
- необработанного на соединении — не больше `MAX_PENDING` запросов и
  `MAX_BYTES` байт строк (запросы в работе и извещения в очереди вместе);
  сверх того чтение приостанавливается, пока место не освободится: сосед
  упирается в собственную запись, а память исполнителя не растёт;
- вызов сверх доли потоков своего класса ждёт места недолго, затем `busy`;
- извещения исполняются по одному, в порядке прихода, и дескрипторов не несут;
- запись одного сообщения ограничена по времени: сосед не читает — закрыто;
- дескрипторы, которые не удалось отнести к сообщению, закрывают соединение.
Пока чтение стоит, не читаются и ответы на свои встречные вызовы — они
получат `timeout`; у честного соседа столько необработанного не бывает.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any, Awaitable, Callable, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Broken, Meta, Request, Response
from awgbot.proto.transport.base import BatchCall, Link, Result, as_remote, check_outgoing
from awgbot.proto.transport.fds import close_all
from awgbot.proto.workers import Workers

log = logging.getLogger("awgbot.proto")

MAX_PENDING: Final = 64                 # запросов в работе на соединение
MAX_NOTICES: Final = 256                # извещений в очереди соединения
MAX_BYTES: Final = 4 * (1 << 20)        # байт строк, ещё не обработанных, на соединение


class Peer:
    """Соединение: читает строки, раздаёт ответы ждущим вызовам, входящие
    запросы отдаёт своему диспетчеру (если он есть)."""

    def __init__(self, link: Link, *, part: str, via: str = "", dispatcher: Dispatcher | None = None,
                 workers: Workers | None = None, session: Session | None = None,
                 on_notify: Callable[[Request], Awaitable[None]] | None = None,
                 on_greeted: Callable[["Peer"], Awaitable[None]] | None = None) -> None:
        """`via` — имя части соседа (оно стоит в отказах своих вызовов; пусто —
        берётся из его привета). `dispatcher` и `workers` — свои операции,
        которые вправе звать сосед (его класс — в `session`). `on_notify` —
        извещения, которым в диспетчере операции нет (события, факты); без
        привета соседа не зовётся. `on_greeted` — сосед представился, его
        операции можно звать."""
        if dispatcher is not None and (workers is None or session is None):
            raise TypeError("диспетчеру соединения нужны потоки и сессия с классом соседа")
        self._link: Final = link
        self._part: Final = part
        self._via: Final = via
        self._dispatcher: Final = dispatcher
        self._workers: Final = workers
        self._session: Final = session if session is not None else Session("peer")
        self._on_notify: Final = on_notify
        self._on_greeted: Final = on_greeted
        self._ids: Final = itertools.count(1)
        self._waiting: dict[int, asyncio.Future[tuple[Response, list[int]]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._side: set[asyncio.Task[None]] = set()
        self._bytes = 0
        self._room: Final = asyncio.Event()
        self._room.set()
        self._notices: asyncio.Queue[tuple[Request, int]] = asyncio.Queue(MAX_NOTICES)
        self._notifier: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def session(self) -> Session:
        return self._session

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def via(self) -> str:
        return self._via or self._session.part or self._session.client

    def _greeted(self) -> bool:
        """Можно ли принимать от соседа что-то, кроме привета."""
        return self._dispatcher is None or self._dispatcher.greeter is None or self._session.greeted

    # ── чтение ───────────────────────────────────────────────────────────────
    async def serve(self) -> None:
        """Читать до закрытия канала. Ждущие вызовы получают `unavailable`."""
        if self._closed:                                         # вызов упёрся в закрытый канал раньше, чем началось чтение
            return
        self._notifier = asyncio.ensure_future(self._notify_loop())
        try:
            while True:
                while len(self._tasks) >= MAX_PENDING or self._bytes > MAX_BYTES:
                    self._room.clear()                           # место кончилось: дальше не читаем
                    await self._room.wait()
                    if self._closed:
                        return
                line = await self._link.read()
                if line is None:
                    return
                try:
                    msg = frame.parse(line)
                except ApiError as e:
                    await self._send(Response(e.ident, error=e))
                    if e.name == "limit" or self._link.pending_fds():
                        return                                   # чьи это дескрипторы — уже не узнать
                    continue
                await self._accept(msg, len(line))
                if self._link.idle() and self._link.pending_fds():
                    # всё пришедшее разобрано, а дескрипторы остались: их не заявило ни одно сообщение
                    raise ApiError("frame", {"why": "fds_unclaimed"})
        except ApiError as e:                                    # потолок строки, дескрипторы без хозяина
            log.warning("соединение %s закрыто: %s %r", self._session.client, e.name, e.data)
            await self._send(Response(None, error=e))
        except OSError as e:
            log.info("соединение %s закрыто: %s", self._session.client, e)
        finally:
            self._shutdown()

    async def _accept(self, msg: "frame.Message | list[frame.Message | Broken]", size: int) -> None:
        if isinstance(msg, list):
            await self._accept_batch(msg, size)
        elif isinstance(msg, Response):
            self._answer(msg)
        elif not self._greeted() and msg.method != "hello":
            self._link.drop_fds()
            if msg.id is not None:
                await self._send(Response(msg.id, error=ApiError("denied", {"why": "hello"})))
            else:
                self._session.note("before_hello")
        elif msg.id is None:
            if msg.meta.fds:                                     # дескриптор извещению отдать некому и вернуть не с чем
                self._link.drop_fds()
                await self._send(Response(None, error=ApiError("frame", {"why": "fd_in_notice"})))
                return
            self._bytes += size
            await self._notices.put((msg, size))                 # очередь полна — чтение ждёт, сосед упрётся в запись
        else:
            try:
                fds = self._link.take_fds(msg.meta.fds)
            except ApiError as e:
                self._link.drop_fds()                            # заявлено больше, чем пришло: пришедшие — долой
                await self._send(Response(msg.id, error=e))
                return
            self._spawn(self._serve_one(msg, fds), size)

    async def _accept_batch(self, msg: "list[frame.Message | Broken]", size: int) -> None:
        if all(isinstance(m, (Response, Broken)) for m in msg) and any(isinstance(m, Response) for m in msg):
            for m in msg:                                        # ответы на свою пачку
                if isinstance(m, Response):
                    self._answer(m)
                elif isinstance(m, Broken) and m.id is not None:
                    waiter = self._waiting.pop(m.id, None)
                    if waiter is not None and not waiter.done():
                        waiter.set_exception(m.error)
            return
        self._link.drop_fds()                                    # дескрипторов в пачке нет
        requests = [m for m in msg if isinstance(m, Request)]
        if len(requests) != len(msg):
            # в пачке есть негодное: не исполняется ничего, каждый читаемый номер получает свой отказ
            out = [Response(m.id, error=m.error if isinstance(m, Broken) else ApiError("frame", {"why": "batch"}))
                   for m in msg if isinstance(m, (Request, Broken)) and m.id is not None]
            if out:
                await self._write(frame.dump([r.to_wire() for r in out]))
            else:
                await self._send(Response(None, error=ApiError("frame", {"why": "batch"})))
            return
        if not self._greeted():
            await self._write(frame.dump([Response(r.id, error=ApiError("denied", {"why": "hello"})).to_wire()
                                          for r in requests if r.id is not None] or [
                                              Response(None, error=ApiError("denied", {"why": "hello"})).to_wire()]))
            return
        self._spawn(self._serve_batch(requests), size)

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

    def _spawn(self, coro: Awaitable[None], size: int) -> None:
        self._bytes += size
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(lambda done: self._done(done, size))

    def _done(self, task: asyncio.Task[None], size: int) -> None:
        self._tasks.discard(task)
        self._free(size)
        if not task.cancelled() and task.exception() is not None:
            log.error("соединение %s: сбой обработки запроса", self._session.client, exc_info=task.exception())

    def _free(self, size: int) -> None:
        self._bytes -= size
        if len(self._tasks) < MAX_PENDING and self._bytes <= MAX_BYTES:
            self._room.set()

    def _aside(self, coro: Awaitable[None]) -> None:
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._side.add(task)
        task.add_done_callback(self._side.discard)

    async def _serve_one(self, req: Request, fds: list[int]) -> None:
        if self._dispatcher is None or self._workers is None:
            close_all(fds)
            await self._send(Response(req.id, error=ApiError("unknown_op", {"op": req.method[:64]})))
            return
        wait = min(timeouts.LOCAL_QUEUE, timeouts.call_ms(req.meta.dl) / 1000)
        try:
            resp, out_fds = await self._workers.run(self._session.client, self._dispatcher.handle,
                                                    self._session, req, fds, wait=wait,
                                                    discard=lambda done: close_all(done[1]))
        except ApiError as e:                                    # доля потоков класса занята
            close_all(fds)
            await self._send(Response(req.id, error=e))
            return
        try:
            if resp is not None:
                await self._send(resp, out_fds)
        finally:
            close_all(out_fds)                                   # владение ушло с сообщением — или отдать некому
        if req.method != "hello" or resp is None:
            return
        if resp.error is not None and resp.error.name == "version":
            self._shutdown()                                     # части разных поставок: сессии нет
        elif resp.error is None and self._on_greeted is not None and not self._closed:
            self._aside(self._guard(self._on_greeted(self), "обработчик соединения"))

    async def _serve_batch(self, reqs: list[Request]) -> None:
        def refuse(error: ApiError) -> list[Response]:
            return [Response(r.id, error=ApiError(error.name, error.data)) for r in reqs if r.id is not None]

        if self._dispatcher is None or self._workers is None:
            out = [Response(r.id, error=ApiError("unknown_op", {"op": r.method[:64]})) for r in reqs if r.id is not None]
        else:
            wait = min(timeouts.LOCAL_QUEUE, max(timeouts.call_ms(r.meta.dl) for r in reqs) / 1000)
            try:
                out = await self._workers.run(self._session.client, self._dispatcher.handle_batch,
                                              self._session, reqs, wait=wait)
            except ApiError as e:
                out = refuse(e)
        if not out:
            return
        try:
            line = frame.dump([r.to_wire() for r in out])
        except ApiError as e:                                    # ответы вместе не поместились в строку
            line = frame.dump([r.to_wire() for r in refuse(e)])
        await self._write(line)

    async def _guard(self, work: Awaitable[None], what: str) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:                                        # noqa: BLE001 — обработчику некому ответить
            log.exception("соединение %s: %s — сбой", self._session.client, what)

    async def _notify_loop(self) -> None:
        """Извещения — по одному, в порядке прихода."""
        while True:
            req, size = await self._notices.get()
            try:
                if (self._dispatcher is not None and self._workers is not None
                        and req.method in self._dispatcher.ops):
                    await self._workers.run(self._session.client, self._dispatcher.handle, self._session, req, (),
                                            wait=timeouts.LOCAL_NOTICE)
                elif self._on_notify is not None:
                    await self._on_notify(req)
            except asyncio.CancelledError:
                raise
            except ApiError as e:                                # исполнитель так и не освободился
                if self._session.note("notice_dropped"):
                    log.warning("соединение %s: извещение %s не исполнено: %s", self._session.client,
                                req.method, e.name)
            except Exception:                                    # noqa: BLE001 — извещению некому ответить
                log.exception("соединение %s: извещение %s не обработано", self._session.client, req.method)
            finally:
                self._free(size)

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
        """Вызвать операцию соседа. Любой отказ — `RemoteError`: сосед отказал —
        с его кодом; пропал — `unavailable`; не ответил за потолок (запись в
        счёт) — `timeout`."""
        try:
            return await self._call(method, params, actor, idem, dl, fds)
        except ApiError as e:
            raise as_remote(e, self.via) from None

    async def _call(self, method: str, params: Mapping[str, Any] | None, actor: str | None,
                    idem: str | None, dl: int | None, fds: Sequence[int]) -> Result:
        if self._closed:
            raise ApiError("unavailable", {"why": "closed"})
        check_outgoing(method, fds, self.via)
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
                    raise ApiError("unavailable", {"why": "write", "os": str(e)[:120]}) from None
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
        Ответы — в порядке запросов; на месте отказанного — его `RemoteError`."""
        try:
            return await self._call_batch(calls, actor, dl)
        except ApiError as e:
            raise as_remote(e, self.via) from None

    async def _call_batch(self, calls: Sequence[BatchCall], actor: str | None, dl: int | None) -> list[Any]:
        if self._closed:
            raise ApiError("unavailable", {"why": "closed"})
        if not 0 < len(calls) <= frame.MAX_BATCH:
            raise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})
        limit = timeouts.call_ms(dl)
        loop = asyncio.get_running_loop()
        idents: list[int] = []
        wire: list[dict[str, Any]] = []
        waiters: list[asyncio.Future[tuple[Response, list[int]]]] = []
        for method, params in calls:
            check_outgoing(method, (), self.via)
            ident = next(self._ids)
            meta = Meta(actor, None, limit, reqlog.origin(self._part, ident), 0).checked()
            wire.append(Request(method, dict(params), meta, ident).to_wire())
            idents.append(ident)
        line = frame.dump(wire)
        for ident in idents:
            waiters.append(loop.create_future())
            self._waiting[ident] = waiters[-1]
        try:
            async with asyncio.timeout(limit / 1000 + 1.0):
                try:
                    await self._link.write(line)
                except OSError as e:
                    self._shutdown()
                    raise ApiError("unavailable", {"why": "write", "os": str(e)[:120]}) from None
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
            if isinstance(item, ApiError):
                out.append(as_remote(item, self.via))
            elif isinstance(item, BaseException):
                out.append(RemoteError("unavailable", {"why": "closed"}, via=self.via))
            else:
                resp, got = item
                close_all(got)
                out.append(as_remote(resp.error, self.via) if resp.error is not None else resp.result)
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
        if self._notifier is not None:
            self._notifier.cancel()                              # и при повторном закрытии: задача могла появиться позже
        if self._closed:
            return
        self._closed = True
        self._link.close()
        self._room.set()
        for task in list(self._side):
            task.cancel()
        while not self._notices.empty():
            self._notices.get_nowait()
        for waiter in list(self._waiting.values()):
            if not waiter.done():
                waiter.set_exception(ApiError("unavailable", {"why": "closed"}))
                waiter.add_done_callback(_retrieved)
        self._waiting.clear()
        repeated = {kind: n for kind, n in self._session.noted().items() if n > 1}
        if repeated:
            log.warning("соединение %s закрыто; повторялось: %s", self._session.client,
                        ", ".join(f"{kind} ×{n}" for kind, n in sorted(repeated.items())))

    def shut(self) -> None:
        """Закрыть канал сразу, не дожидаясь запросов, отданных потокам."""
        self._shutdown()

    async def aclose(self, *, wait: float = 2.0) -> None:
        """Закрыть. Запросы, уже отданные потокам, не отменяются — их дожидаются
        до `wait` секунд: действие доводится до конца, а итог (и дескриптор при
        нём) закрывается обработчиком, а не теряется."""
        self._shutdown()
        side = [t for t in (self._notifier, *self._side) if t is not None]
        if side:
            await asyncio.gather(*side, return_exceptions=True)
        if self._tasks and wait > 0:
            await asyncio.wait(list(self._tasks), timeout=wait)

    def tasks(self) -> list[asyncio.Task[None]]:
        """Запросы в работе — чтобы дождаться их разом у нескольких соединений."""
        return list(self._tasks)


def _retrieved(waiter: "asyncio.Future[Any]") -> None:
    """Отказ ждущему при закрытии: его может уже никто не ждать — исключение считается прочитанным."""
    if not waiter.cancelled():
        waiter.exception()

"""peer.py — соединение: асинхронное и симметричное.

Обе стороны могут спрашивать по одному каналу: бот зовёт агента, агент —
бота. Соединение читает строки, раздаёт ответы ждущим вызовам, а входящие
запросы отдаёт своему диспетчеру.

Правила соединения, которые держат исполнителя на ногах при неисправном
соседе:
- до привета принимается только запрос привета: любое иное сообщение —
  запрос, извещение, ответ, пачка, неразборчивая строка — получает отказ, и
  соединение закрывается. Привет исполняется на месте, без потока и доли
  класса: следующая строка читается уже после него, занятая доля привету не
  мешает;
- строка, начатая и не законченная за срок записи, закрывает соединение:
  байты и дескрипторы недосланного сообщения исполнитель не держит;
- каждая принятая строка — шаг цикла событий: поток строк одного соединения
  не отнимает цикл у остальных;
- необработанного на соединении — не больше `MAX_PENDING` запросов и
  `MAX_BYTES` веса строк (вес — оценка памяти после разбора, `frame.weight`);
  сверх того чтение приостанавливается, пока место не освободится: сосед
  упирается в собственную запись, а память исполнителя не растёт;
- ответы, ждущие записи, тоже в счёте: пока их больше `MAX_BYTES`, новая
  работа не начинается;
- вызов сверх доли потоков своего класса ждёт места недолго, затем `busy`;
- извещения исполняются по одному, в порядке прихода, и дескрипторов не несут.
  Извещение — сигнал, а не данные: чтение из-за них не останавливается, при
  полной очереди лишние отбрасываются со счётом, обработчик перечитывает
  состояние, а не полагается на содержимое каждого извещения;
- запись одного сообщения ограничена по времени: сосед не читает — закрыто;
- дескрипторы снимаются ровно в заявленном сообщением числе: вместе со
  строкой ядро может отдать и дескрипторы следующего сообщения (Linux).
  Заявлено больше, чем пришло, или дескрипторы остались без сообщения —
  соединение закрывается;
- строки журнала о событиях, которые вызывает сосед, — редкие (раз за срок на
  вид): поток соединений журнал не затопит.
Пока чтение стоит, не читаются и ответы на свои встречные вызовы — они
получат `timeout`; у честного соседа столько необработанного не бывает.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.frame import Broken, Request, Response
from awgbot.proto.transport.base import BatchCall, Link, Result, as_remote
from awgbot.proto.transport.fds import close_all
from awgbot.proto.transport.outgoing import Outgoing
from awgbot.proto.workers import Workers

log = logging.getLogger("awgbot.proto")

MAX_PENDING: Final = 64                 # запросов в работе на соединение
MAX_NOTICES: Final = 256                # извещений в очереди соединения
MAX_BYTES: Final = 4 * (1 << 20)        # вес строк, ещё не обработанных, на соединение; столько же — ответов, ждущих записи


class Peer:
    """Соединение: читает строки, раздаёт ответы ждущим вызовам, входящие
    запросы отдаёт своему диспетчеру (если он есть)."""

    def __init__(self, link: Link, *, part: str, via: str = "", dispatcher: Dispatcher | None = None,
                 workers: Workers | None = None, session: Session | None = None,
                 on_notify: Callable[[Request], Awaitable[None]] | None = None,
                 on_greeted: Callable[["Peer"], Awaitable[None]] | None = None,
                 sparse: reqlog.Sparse | None = None) -> None:
        """`via` — имя части соседа (оно стоит в отказах своих вызовов; пусто —
        берётся из его привета). `dispatcher` и `workers` — свои операции,
        которые вправе звать сосед (его класс — в `session`). `on_notify` —
        извещения, которым в диспетчере операции нет (события, факты); без
        привета соседа не зовётся; обработчик перечитывает состояние и соседа
        по этому же соединению не ждёт. `on_greeted` — сосед представился, его
        операции можно звать. `sparse` — общий на исполнителя счётчик редких
        строк журнала (у сервера — один на все соединения)."""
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
        self._sparse: Final = sparse if sparse is not None else reqlog.Sparse(log)
        self._calls: Final = Outgoing(link, part=part, via=lambda: self.via, closed=lambda: self._closed,
                                      shut=self._shutdown, write=self._write)
        self._tasks: set[asyncio.Task[None]] = set()
        self._side: set[asyncio.Task[None]] = set()
        self._bytes = 0                                          # вес запросов в работе
        self._room: Final = asyncio.Event()
        self._room.set()
        self._out = 0                                            # байт ответов, ждущих записи
        self._drained: Final = asyncio.Event()
        self._drained.set()
        self._notices: asyncio.Queue[tuple[Request, int]] = asyncio.Queue(MAX_NOTICES)
        self._notice_bytes = 0                                   # вес извещений в очереди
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

    def _say(self, kind: str, level: int, text: str, *args: object) -> None:
        """Строка журнала о событии, которое вызывает сосед, — редкая на вид и класс."""
        self._sparse.say(f"{kind}:{self._session.client}", level, text, *args)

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
                await asyncio.sleep(0)                           # строка — шаг цикла: поток строк не отнимает его у остальных
                try:
                    msg = frame.parse(line)
                except ApiError as e:
                    await self._send(Response(e.ident, error=e))
                    if e.name == "limit" or self._link.pending_fds() or not self._greeted():
                        return                                   # чьи это дескрипторы — уже не узнать; до привета — только привет
                    continue
                await self._accept(msg, frame.weight(line))
                if self._link.idle() and self._link.pending_fds():
                    # всё пришедшее разобрано, а дескрипторы остались: их не заявило ни одно сообщение
                    raise ApiError("frame", {"why": "fds_unclaimed"})
        except ApiError as e:                                    # потолок строки, дескрипторы без хозяина
            self._say("refused", logging.WARNING, "соединение %s закрыто: %s %r", self._session.client, e.name, e.data)
            await self._send(Response(None, error=e))
        except OSError as e:
            self._say("broken", logging.INFO, "соединение %s закрыто: %s", self._session.client, e)
        finally:
            self._shutdown()

    async def _accept(self, msg: "frame.Message | list[frame.Message | Broken]", size: int) -> None:
        if not self._greeted() and not (isinstance(msg, Request) and msg.method == "hello" and msg.id is not None):
            await self._refuse_stranger(msg)                     # до привета — только запрос привета
        elif isinstance(msg, list):
            await self._accept_batch(msg, size)
        elif isinstance(msg, Response):
            self._calls.answer(msg)
        elif msg.id is None:
            if msg.meta.fds:                                     # дескриптор извещению отдать некому и вернуть не с чем
                synced = self._drop_claimed(msg.meta.fds)
                await self._send(Response(None, error=ApiError("frame", {"why": "fd_in_notice"})))
                if not synced:
                    self._shutdown()
                return
            if self._notices.full() or (self._notice_bytes and self._notice_bytes + size > MAX_BYTES):
                self._session.note("notice_overflow")            # сигнал, а не данные: обработчик перечитает состояние
                self._say("notice_overflow", logging.WARNING,
                          "соединение %s: очередь извещений полна — лишние отброшены", self._session.client)
                return
            self._notice_bytes += size
            self._notices.put_nowait((msg, size))
        else:
            try:
                fds = self._link.take_fds(msg.meta.fds)
            except ApiError as e:
                self._link.drop_fds()                            # заявлено больше, чем пришло: чьи пришедшие — не узнать
                await self._send(Response(msg.id, error=e))
                self._shutdown()
                return
            if fds and self._dispatcher is not None and len(fds) != self._dispatcher.fd_arity(self._session, msg.method):
                close_all(fds)                                   # операция столько не берёт: до потока их не держим,
                fds = []                                         # отказ запросу даст диспетчер
            if msg.method == "hello":
                await self._serve_one(msg, fds)                  # привет — на месте: следующая строка читается после него
            else:
                self._spawn(self._serve_one(msg, fds), size)

    async def _refuse_stranger(self, msg: "frame.Message | list[frame.Message | Broken]") -> None:
        """Сосед ещё не представился, а шлёт не привет — запрос, извещение, ответ
        или пачку: каждый читаемый номер запроса получает `denied`, соединение
        закрывается."""
        items = msg if isinstance(msg, list) else [msg]
        self._drop_claimed(sum(m.meta.fds if isinstance(m, Request) else m.fds
                               for m in items if isinstance(m, (Request, Response))))
        out = [Response(m.id, error=ApiError("denied", {"why": "hello"}))
               for m in items if isinstance(m, (Request, Broken)) and m.id is not None]
        if out:
            await self._write(self._lines(out) if isinstance(msg, list) else frame.dump(out[0].to_wire()))
        self._session.note("before_hello")
        self._shutdown()

    def _drop_claimed(self, n: int) -> bool:
        """Закрыть дескрипторы сообщения, которому они не положены, — ровно в
        заявленном числе: следом в очереди могут лежать дескрипторы следующего
        сообщения. `False` — заявлено больше, чем пришло: поток дескрипторов
        разошёлся со строками, пришедшие закрыты все."""
        try:
            close_all(self._link.take_fds(n))
        except ApiError:
            self._link.drop_fds()
            return False
        return True

    def _lines(self, out: Sequence[Response]) -> bytes:
        """Пачка ответов одной строкой; не поместились или не записываются —
        тем же номерам отказ."""
        try:
            return frame.dump([r.to_wire() for r in out])
        except ApiError as e:
            return frame.dump([Response(r.id, error=e.copy()).to_wire() for r in out])

    async def _accept_batch(self, msg: "list[frame.Message | Broken]", size: int) -> None:
        if all(isinstance(m, (Response, Broken)) for m in msg) and any(isinstance(m, Response) for m in msg):
            for m in msg:                                        # ответы на свою пачку
                if isinstance(m, Response):
                    self._calls.answer(m)
                elif isinstance(m, Broken) and m.id is not None:
                    self._calls.refuse(m.id, m.error)
            return
        requests = [m for m in msg if isinstance(m, Request)]
        synced = self._drop_claimed(sum(r.meta.fds for r in requests))    # дескрипторов пачке не положено
        refusal: ApiError | None = None
        if len(requests) != len(msg):
            refusal = ApiError("frame", {"why": "batch"})        # есть негодное: не исполняется ничего
        elif not synced:
            refusal = ApiError("frame", {"why": "fds_short"})
        if refusal is None:
            self._spawn(self._serve_batch(requests), size)
            return
        # каждый читаемый номер получает отказ: негодный элемент — свой, остальные — общий
        out = [Response(m.id, error=m.error if isinstance(m, Broken) else refusal.copy())
               for m in msg if isinstance(m, (Request, Broken)) and m.id is not None]
        if out:
            await self._write(self._lines(out))
        else:
            await self._send(Response(None, error=refusal))
        if not synced:
            self._session.note("fds_short")
            self._shutdown()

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

    async def _writable(self) -> bool:
        """Дождаться, пока ответы, ждущие записи, уместятся в потолок: сосед,
        который шлёт запросы и не читает ответы, новой работы не получает.
        `False` — соединение закрыто."""
        while self._out > MAX_BYTES and not self._closed:
            self._drained.clear()
            await self._drained.wait()
        return not self._closed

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
            await self._send(Response(req.id, error=ApiError("unknown_op", {"op": clip(req.method)})))
            return
        if req.method == "hello":
            # привет — сверка версии и запись в сессию, без ввода-вывода: исполняется в цикле событий,
            # мимо потоков и доли класса — занятая доля не оставит соседа без привета
            resp, out_fds = self._dispatcher.handle(self._session, req, fds)
        else:
            if not await self._writable():
                close_all(fds)
                return
            wait = min(timeouts.LOCAL_QUEUE, timeouts.call_ms(req.meta.dl) / 1000)
            try:
                resp, out_fds = await self._workers.run(self._session.client, self._dispatcher.handle,
                                                        self._session, req, fds, wait=wait,
                                                        discard=lambda done: close_all(done[1]))
            except ApiError as e:                                # доля потоков класса занята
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
            return [Response(r.id, error=error.copy()) for r in reqs if r.id is not None]

        if self._dispatcher is None or self._workers is None:
            out = [Response(r.id, error=ApiError("unknown_op", {"op": clip(r.method)})) for r in reqs if r.id is not None]
        elif not await self._writable():
            return
        else:
            wait = min(timeouts.LOCAL_QUEUE, max(timeouts.call_ms(r.meta.dl) for r in reqs) / 1000)
            try:
                out = await self._workers.run(self._session.client, self._dispatcher.handle_batch,
                                              self._session, reqs, wait=wait)
            except ApiError as e:
                out = refuse(e)
        if out:
            await self._write(self._lines(out))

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
                self._session.note("notice_dropped")
                self._say("notice_dropped", logging.WARNING, "соединение %s: извещение %s не исполнено: %s",
                          self._session.client, clip(req.method), e.name)
            except Exception:                                    # noqa: BLE001 — извещению некому ответить
                log.exception("соединение %s: извещение %s не обработано", self._session.client, req.method)
            finally:
                self._notice_bytes -= size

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
        self._out += len(line)
        try:
            await self._link.write(line, fds)
        except OSError as e:
            self._say("write", logging.INFO, "соединение %s: запись не удалась: %s", self._session.client, e)
            self._shutdown()
        finally:
            self._out -= len(line)
            if self._out <= MAX_BYTES:
                self._drained.set()

    # ── свои вызовы ──────────────────────────────────────────────────────────
    async def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                   idem: str | None = None, dl: int | None = None, fds: Sequence[int] = (),
                   to: int | None = None) -> Result:
        """Вызвать операцию соседа. Любой отказ — `RemoteError`: сосед отказал —
        с его кодом; пропал — `unavailable`; не ответил за потолок (запись в
        счёт) — `timeout`. `to` — адресат запроса (`frame.Meta.to`)."""
        return await self._calls.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds, to=to)

    async def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                         dl: int | None = None, to: int | None = None) -> list[Any]:
        """Пачка вызовов одной строкой (экрану — несколько чтений одним обходом).
        Ответы — в порядке запросов; на месте отказанного — его `RemoteError`. `to` — адресат всех запросов."""
        return await self._calls.call_batch(calls, actor=actor, dl=dl, to=to)

    async def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        """Извещение: ответа не ждут. Что сосед заведомо не примет (имя, размер),
        отвергается до отправки — `RemoteError`."""
        await self._calls.notify(method, params)

    async def hello(self, *, role: str = "", adapter: str = "") -> hello.Welcome:
        """Привет — первым запросом; `version` — версии или отпечатки разошлись."""
        wire, _ = await self.call("hello", hello.request_params(self._part, role=role, adapter=adapter),
                                  dl=int(timeouts.LOCAL_HELLO * 1000))
        try:
            return hello.welcome_of(wire)
        except ApiError as e:                                    # сосед ответил на привет не по форме
            raise as_remote(e, self.via) from None

    # ── закрытие ─────────────────────────────────────────────────────────────
    def _shutdown(self) -> None:
        if self._notifier is not None:
            self._notifier.cancel()                              # и при повторном закрытии: задача могла появиться позже
        if self._closed:
            return
        self._closed = True
        self._link.close()
        self._room.set()
        self._drained.set()
        for task in list(self._side):
            task.cancel()
        while not self._notices.empty():
            self._notices.get_nowait()
        self._calls.fail_all()
        repeated = {kind: n for kind, n in self._session.noted().items() if n > 1}
        if repeated:
            self._say("repeated", logging.WARNING, "соединение %s закрыто; повторялось: %s", self._session.client,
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

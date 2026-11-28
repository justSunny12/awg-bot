"""sync.py — синхронный клиент локального сокета.

Для кода, который сам синхронный: вызовы агента к core из потоков, команды
терминала. Один вызов за раз, соединение и привет — при первом вызове и
заново после обрыва; срок — на вызов целиком.
"""
from __future__ import annotations

import itertools
import socket
import threading
import time
from typing import Any, Callable, Final, Mapping, Sequence, TypeVar

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.errors import ApiError, RemoteError, clip
from awgbot.proto.frame import MAX_FDS, MAX_LINE, Broken, Meta, Request, Response
from awgbot.proto.transport.base import BatchCall, Result, as_remote, check_outgoing
from awgbot.proto.transport.fds import close_all

T = TypeVar("T")
_CHUNK: Final = 65536


class _Own(Exception):
    """Свой отказ до отправки: вызывающему он уходит как есть, соединение им не испорчено."""

    def __init__(self, error: ApiError) -> None:
        super().__init__(error.name)
        self.error: Final = error


class _Unsent(OSError):
    """Строка запроса не ушла: сосед её не исполнял, повтор безопасен и для действия."""


class SyncClient:
    """Синхронный клиент локального сокета: один вызов за раз, соединение и
    привет — при первом вызове и заново после обрыва.

    Отказ `unavailable` с `why: connect` (сосед не принял соединение или привет)
    и `why: unsent` (соединение оборвалось до того, как запрос ушёл целиком —
    сосед перезапустился, пока оно простаивало) значит одно: запрос не
    исполнялся. Неполную строку сосед не разбирает, так что повторить можно и
    действие. Обрыв после отправки — `why: io`: исход неизвестен."""

    def __init__(self, path: str, *, part: str, via: str, role: str = "", adapter: str = "") -> None:
        """`via` — имя части исполнителя на том конце (`core`, `agent`): оно стоит в отказах."""
        self._path: Final = path
        self._part: Final = part
        self._via: Final = via
        self._role: Final = role
        self._adapter: Final = adapter
        self._lock: Final = threading.Lock()
        self._ids: Final = itertools.count(1)
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._fds: list[int] = []
        self.welcome: hello.Welcome | None = None
        hello.fingerprint()                                      # отпечаток поставки — при сборке клиента

    @property
    def via(self) -> str:
        return self._via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        check_outgoing(method, fds, self._via)
        with self._lock:
            return self._guarded(method, lambda: self._call(method, params, actor, idem, dl, fds))

    def greet(self) -> hello.Welcome:
        """Соединение и привет без вызова — проба соседа (вход процесса агента ждёт так службу хоста на
        старте); уже соединён — прежний привет. Отказ — `RemoteError`: `unavailable{why: connect}` (соседа
        нет на сокете, соединение или привет не приняты) либо отказ привета соседом. Соединение остаётся
        для следующего вызова; не нужно — `close`."""
        with self._lock:
            return self._guarded("hello", self._welcome)

    def _welcome(self) -> hello.Welcome:
        assert self.welcome is not None                          # `_guarded` соединился и поздоровался
        return self.welcome

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None, dl: int | None = None) -> list[Any]:
        """Пачка вызовов одной строкой; на месте отказанного — его `RemoteError`."""
        for method, _params in calls:
            check_outgoing(method, (), self._via)
        with self._lock:
            return self._guarded("batch", lambda: self._batch(calls, actor, dl))

    def _guarded(self, label: str, run: Callable[[], T]) -> T:
        """Любой отказ — `RemoteError`. После отказа кадра соединение сбрасывается:
        либо поток строк испорчен у нас, либо сосед закрыл его у себя."""
        try:
            if self._sock is None:
                self._connect()
            return run()
        except _Unsent as e:
            self._drop()
            raise RemoteError("unavailable", {"op": clip(label), "why": "unsent", "os": str(e)[:120]},
                              via=self._via) from None
        except (OSError, EOFError) as e:
            self._drop()
            name = "timeout" if isinstance(e, TimeoutError) else "unavailable"
            raise RemoteError(name, {"op": clip(label), "why": "io", "os": str(e)[:120]}, via=self._via) from None
        except _Own as e:                                        # отвергнуто до отправки: соединение цело
            raise as_remote(e.error, self._via) from None
        except ApiError as e:
            if e.name in ("frame", "parse", "limit"):
                self._drop()
            raise as_remote(e, self._via) from None

    def _connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeouts.LOCAL_CONNECT)
        try:
            sock.connect(self._path)
        except OSError as e:
            sock.close()
            raise ApiError("unavailable", {"why": "connect", "os": str(e)[:120]}) from None
        self._sock, self._buf, self._fds = sock, bytearray(), []
        ident, limit = next(self._ids), int(timeouts.LOCAL_HELLO * 1000)
        params = hello.request_params(self._part, role=self._role, adapter=self._adapter)
        meta = Meta(None, None, limit, reqlog.origin(self._part, ident), 0)
        try:
            wire, _ = self._exchange(ident, frame.dump(Request("hello", params, meta, ident).to_wire()), limit, ())
        except (OSError, EOFError) as e:
            self._drop()
            raise ApiError("unavailable", {"why": "connect", "os": str(e)[:120]}) from None
        except ApiError:
            self._drop()
            raise
        self.welcome = hello.welcome_of(wire)

    def _send(self, line: bytes, fds: Sequence[int], deadline: float) -> None:
        sock = self._sock
        assert sock is not None
        sock.settimeout(_left(deadline))
        try:
            if fds:
                sent = socket.send_fds(sock, [line], list(fds))
                line = line[sent:]
            sock.sendall(line)
        except TimeoutError:
            raise                                                # сосед есть, но не читает: это срок, а не отсутствие
        except OSError as e:
            raise _Unsent(str(e)) from None

    def _call(self, method: str, params: Mapping[str, Any] | None, actor: str | None, idem: str | None,
              dl: int | None, fds: Sequence[int]) -> Result:
        ident, limit = next(self._ids), timeouts.call_ms(dl)
        try:
            meta = Meta(actor, idem, limit, reqlog.origin(self._part, ident), len(fds)).checked()
            line = frame.dump(Request(method, dict(params or {}), meta, ident).to_wire())
        except ApiError as e:
            raise _Own(e) from None
        return self._exchange(ident, line, limit, fds)

    def _batch(self, calls: Sequence[BatchCall], actor: str | None, dl: int | None) -> list[Any]:
        limit = timeouts.call_ms(dl)
        idents: list[int] = []
        wire: list[dict[str, Any]] = []
        try:
            if not 0 < len(calls) <= frame.MAX_BATCH:
                raise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})
            for method, params in calls:
                ident = next(self._ids)
                meta = Meta(actor, None, limit, reqlog.origin(self._part, ident), 0).checked()
                wire.append(Request(method, dict(params), meta, ident).to_wire())
                idents.append(ident)
            line = frame.dump(wire)
        except ApiError as e:
            raise _Own(e) from None
        return self._exchange_batch(idents, line, limit)

    def _exchange(self, ident: int, line: bytes, limit: int, fds: Sequence[int]) -> Result:
        deadline = time.monotonic() + limit / 1000 + 1.0         # срок — на вызов целиком, а не на каждое чтение
        self._send(line, fds, deadline)
        while True:
            msg = frame.parse(self._line(deadline))
            if isinstance(msg, Response) and msg.id == ident:
                got = self._take(msg.fds)
                if msg.error is not None:
                    close_all(got)
                    raise _remote(msg.error)
                return msg.result, got
            self._skip(msg)

    def _exchange_batch(self, idents: Sequence[int], line: bytes, limit: int) -> list[Any]:
        deadline = time.monotonic() + limit / 1000 + 1.0
        self._send(line, (), deadline)
        found: dict[int, Any] = {}
        while len(found) < len(idents):
            msg = frame.parse(self._line(deadline))
            for item in msg if isinstance(msg, list) else [msg]:
                if isinstance(item, Response) and item.id is not None and item.id in idents:
                    close_all(self._take(item.fds))
                    found[item.id] = (as_remote(item.error, self._via) if item.error is not None
                                      else item.result)
                elif isinstance(item, Broken):
                    if item.id is not None and item.id in idents:
                        found[item.id] = as_remote(item.error, self._via)
                else:
                    self._skip(item)
        return [found[i] for i in idents]

    def _take(self, n: int) -> list[int]:
        if n > len(self._fds):
            close_all(self._fds)
            self._fds = []
            raise ApiError("frame", {"why": "fds_short"})
        got, self._fds = self._fds[:n], self._fds[n:]
        return got

    def _skip(self, msg: "frame.Message | list[frame.Message | Broken]") -> None:
        """Чужое сообщение (извещение, ответ на брошенный вызов): его дескрипторы
        закрываются здесь, а не достаются следующему ответу."""
        for item in msg if isinstance(msg, list) else [msg]:
            if isinstance(item, Broken):
                continue
            if isinstance(item, Response):
                if item.id is None and item.error is not None:
                    raise _remote(item.error)                    # сосед отказал всему соединению
                close_all(self._take(item.fds))
            else:
                close_all(self._take(item.meta.fds))

    def _line(self, deadline: float) -> bytes:
        sock = self._sock
        assert sock is not None
        while True:
            cut = self._buf.find(b"\n")
            if cut >= 0:
                line = bytes(self._buf[:cut])
                del self._buf[:cut + 1]
                return line
            if len(self._buf) > MAX_LINE:
                raise ApiError("limit", {"why": "line", "max": MAX_LINE})
            sock.settimeout(_left(deadline))
            data, fds, _flags, _addr = socket.recv_fds(sock, _CHUNK, MAX_FDS)
            self._fds.extend(fds)
            if len(self._fds) > 2 * MAX_FDS:
                raise ApiError("limit", {"why": "fds", "max": MAX_FDS})
            if not data:
                raise EOFError("сосед закрыл соединение")
            self._buf += data

    def _drop(self) -> None:
        close_all(self._fds)
        self._fds = []
        if self._sock is not None:
            self._sock.close()
        self._sock = None

    def close(self) -> None:
        with self._lock:
            self._drop()


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("потолок времени вызова истёк")
    return left


def _remote(error: ApiError) -> ApiError:
    """Отказ, пришедший от соседа (в отличие от найденного у себя)."""
    return error.from_neighbour() if error.name in ("frame", "parse", "limit") else error

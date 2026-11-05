"""inproc.py — вызов в процессе: тот же диспетчер без сокета.

Запрос и ответ всегда проходят через строку провода (`json.dumps` и разбор
кадра): то, что не сериализуется или не проходит кадр, падает здесь так же,
как упало бы на сокете. Дескрипторы получатель получает копиями, класс
клиента задаётся при сборке и проверяется тем же кодом. Потоков и потолка
ожидания нет: вызов исполняется в потоке вызывающего.
"""
from __future__ import annotations

import asyncio
import itertools
from typing import Any, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Meta, Request, Response
from awgbot.proto.transport.base import BatchCall, Result, as_remote, check_outgoing
from awgbot.proto.transport.fds import close_all, dup_all


class InProc:
    def __init__(self, dispatcher: Dispatcher, *, client: str, part: str, via: str) -> None:
        """`via` — имя части исполнителя (`core`, `agent`): оно стоит в отказах."""
        self._dispatcher: Final = dispatcher
        self._part: Final = part
        self._via: Final = via
        self._ids: Final = itertools.count(1)
        self.session: Final = Session(client)
        hello.fingerprint()                                      # отпечаток поставки — при сборке клиента

    @property
    def via(self) -> str:
        return self._via

    def _request(self, method: str, params: Mapping[str, Any] | None, actor: str | None, idem: str | None,
                 dl: int | None, fds: int) -> dict[str, Any]:
        ident = next(self._ids)
        meta = Meta(actor, idem, timeouts.call_ms(dl), reqlog.origin(self._part, ident), fds).checked()
        return Request(method, dict(params or {}), meta, ident).to_wire()

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        """Любой отказ — `RemoteError`, как у сокета."""
        try:
            return self._call(method, params, actor, idem, dl, fds)
        except ApiError as e:
            raise as_remote(e, self._via) from None

    def _call(self, method: str, params: Mapping[str, Any] | None, actor: str | None,
              idem: str | None, dl: int | None, fds: Sequence[int]) -> Result:
        check_outgoing(method, fds, self._via)
        sent = frame.parse(frame.dump(self._request(method, params, actor, idem, dl, len(fds))))
        assert isinstance(sent, Request)
        try:
            given = dup_all(fds)
        except OSError as e:                                     # предел файлов процесса
            raise ApiError("unavailable", {"why": "fds", "os": str(e)[:120]}) from None
        resp, out_fds = self._dispatcher.handle(self.session, sent, given)
        assert resp is not None
        try:
            back = frame.parse(frame.dump(resp.to_wire()))
        except ApiError:
            close_all(out_fds)
            raise
        assert isinstance(back, Response)
        if back.error is not None:
            close_all(out_fds)
            raise back.error
        try:
            got = dup_all(out_fds)
        except OSError as e:
            raise ApiError("unavailable", {"why": "fds", "os": str(e)[:120]}) from None
        finally:
            close_all(out_fds)
        return back.result, got

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None, dl: int | None = None) -> list[Any]:
        """Пачка вызовов одной строкой; на месте отказанного — его `RemoteError`."""
        try:
            return self._call_batch(calls, actor, dl)
        except ApiError as e:
            raise as_remote(e, self._via) from None

    def _call_batch(self, calls: Sequence[BatchCall], actor: str | None, dl: int | None) -> list[Any]:
        if not 0 < len(calls) <= frame.MAX_BATCH:
            raise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})
        for method, _params in calls:
            check_outgoing(method, (), self._via)
        wire = [self._request(method, params, actor, None, dl, 0) for method, params in calls]
        sent = frame.parse(frame.dump(wire))
        assert isinstance(sent, list)
        reqs = [m for m in sent if isinstance(m, Request)]
        out = self._dispatcher.handle_batch(self.session, reqs)
        try:
            back = frame.parse(frame.dump([r.to_wire() for r in out]))
        except ApiError as e:                                    # ответы вместе не поместились в строку
            return [RemoteError.of(e, self._via) for _ in reqs]
        by_id = {r.id: r for r in (back if isinstance(back, list) else [back]) if isinstance(r, Response)}
        found: list[Any] = []
        for r in reqs:
            got = by_id[r.id]
            found.append(as_remote(got.error, self._via) if got.error is not None else got.result)
        return found

    async def acall(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                    idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        return await asyncio.to_thread(self.call, method, params, actor=actor, idem=idem, dl=dl, fds=fds)

    def hello(self, *, role: str = "", adapter: str = "") -> hello.Welcome:
        wire, _ = self.call("hello", hello.request_params(self._part, role=role, adapter=adapter))
        return hello.welcome_of(wire)

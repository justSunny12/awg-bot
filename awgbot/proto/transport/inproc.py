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
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request, Response
from awgbot.proto.transport.base import BatchCall, Result
from awgbot.proto.transport.fds import close_all, dup_all


class InProc:
    def __init__(self, dispatcher: Dispatcher, *, client: str, part: str) -> None:
        self._dispatcher: Final = dispatcher
        self._part: Final = part
        self._ids: Final = itertools.count(1)
        self.session: Final = Session(client)
        hello.fingerprint()                                      # отпечаток поставки — при сборке клиента

    def _request(self, method: str, params: Mapping[str, Any] | None, actor: str | None, idem: str | None,
                 dl: int | None, fds: int) -> dict[str, Any]:
        ident = next(self._ids)
        meta = Meta(actor, idem, timeouts.call_ms(dl), reqlog.origin(self._part, ident), fds).checked()
        return Request(method, dict(params or {}), meta, ident).to_wire()

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        sent = frame.parse(frame.dump(self._request(method, params, actor, idem, dl, len(fds))))
        assert isinstance(sent, Request)
        resp, out_fds = self._dispatcher.handle(self.session, sent, dup_all(fds))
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
        finally:
            close_all(out_fds)
        return back.result, got

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None, dl: int | None = None) -> list[Any]:
        """Пачка вызовов одной строкой; на месте отказанного — его `ApiError`."""
        if not 0 < len(calls) <= frame.MAX_BATCH:
            raise ApiError("limit", {"why": "размер пачки", "max": frame.MAX_BATCH})
        wire = [self._request(method, params, actor, None, dl, 0) for method, params in calls]
        sent = frame.parse(frame.dump(wire))
        assert isinstance(sent, list)
        reqs = [m for m in sent if isinstance(m, Request)]
        out = self._dispatcher.handle_batch(self.session, reqs)
        try:
            back = frame.parse(frame.dump([r.to_wire() for r in out]))
        except ApiError as e:                                    # ответы вместе не поместились в строку
            return [ApiError(e.name, e.data) for _ in reqs]
        by_id = {r.id: r for r in (back if isinstance(back, list) else [back]) if isinstance(r, Response)}
        return [by_id[r.id].error if by_id[r.id].error is not None else by_id[r.id].result for r in reqs]

    async def acall(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                    idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        return await asyncio.to_thread(self.call, method, params, actor=actor, idem=idem, dl=dl, fds=fds)

    def hello(self, *, role: str = "", adapter: str = "") -> hello.Welcome:
        wire, _ = self.call("hello", hello.request_params(self._part, role=role, adapter=adapter))
        return hello.welcome_of(wire)

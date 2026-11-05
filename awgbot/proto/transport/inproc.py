"""inproc.py — вызов в процессе: тот же диспетчер без сокета.

Запрос и ответ всегда проходят через строку провода (`json.dumps` и разбор
кадра): то, что не сериализуется или не проходит кадр, падает здесь так же,
как упало бы на сокете. Дескрипторы получатель получает копиями, класс
клиента задаётся при сборке и проверяется тем же кодом.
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
from awgbot.proto.transport.base import Result
from awgbot.proto.transport.fds import close_all, dup_all


class InProc:
    def __init__(self, dispatcher: Dispatcher, *, client: str, part: str) -> None:
        self._dispatcher: Final = dispatcher
        self._part: Final = part
        self._ids: Final = itertools.count(1)
        self.session: Final = Session(client)

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        ident = next(self._ids)
        meta = Meta(actor, idem, timeouts.call_ms(dl), reqlog.origin(self._part, ident), len(fds))
        sent = frame.parse(frame.dump(Request(method, dict(params or {}), meta, ident).to_wire()))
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
        got = dup_all(out_fds)
        close_all(out_fds)
        return back.result, got

    async def acall(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
                    idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        return await asyncio.to_thread(self.call, method, params, actor=actor, idem=idem, dl=dl, fds=fds)

    def hello(self, *, role: str = "", adapter: str = "") -> hello.Welcome:
        wire, _ = self.call("hello", hello.request_params(self._part, role=role, adapter=adapter))
        return hello.welcome_of(wire)

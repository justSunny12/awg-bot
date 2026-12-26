"""Стенд части вызовов `gw.calls`: настоящий диспетчер провода над пробным модулем, подставные канал и участники.

Пробный модуль `t` — пять операций: `look` (чтение), `bump` (действие, считает исполнения), `slow` (действие,
ждёт, пока тест его отпустит), `big` (чтение с ответом заданной длины), `take` (действие с дескриптором). Диспетчер — `proto.dispatch.Dispatcher`
класса «сервер по каналу» с акторами шире, чем у провода агента (`telegram:`, `adapter:`, `cli:root`): так
сверка актора самой части видна отдельно от правила акторов провода. Канал — запись `send`/`queue` со словами;
участники — `identity.of_binding`: администратор — подписчик `ADMIN_ID`, прочие — участник без роли или никто.
"""
from __future__ import annotations

import json
import threading
from typing import Any

from awgbot.agent.gw.calls.model import CLASS
from awgbot.agent.gw.calls.part import Part
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel.wiring import Halt, Plug
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd
from tests5.kit import fake

WAIT_S = 10.0
ADMIN_ID, USER_ID = "5", "6"
ADMIN = f"telegram:{ADMIN_ID}"
CID = "0123456789abcdef"


class T:
    def __init__(self) -> None:
        self.bumps = 0
        self.slow_in = threading.Event()
        self.slow_go = threading.Event()
        self.size = 10

    @read
    def look(self) -> int:
        return 7

    @act
    def bump(self) -> int:
        self.bumps += 1
        return self.bumps

    @act
    def slow(self) -> int:
        self.slow_in.set()
        assert self.slow_go.wait(WAIT_S)
        return 1

    @read
    def big(self) -> str:
        return "x" * self.size

    @act
    def take(self, fd: Fd) -> int:
        self.bumps += 1
        return 1


class Spy:
    """Диспетчер стенда, который считает, сколько раз до него дошли: отказ части — до диспетчера."""

    def __init__(self, inner: Dispatcher) -> None:
        self.inner = inner
        self.reached = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def handle(self, *args: Any, **kw: Any) -> Any:
        self.reached += 1
        return self.inner.handle(*args, **kw)

    def handle_batch(self, *args: Any, **kw: Any) -> Any:
        self.reached += 1
        return self.inner.handle_batch(*args, **kw)


class Wire:
    """Подставной канал: что ушло `send` (теряется с сессией) и что `queue` (обязано дойти)."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, Any]]] = []
        self._cv = threading.Condition()

    def _put(self, how: str, kind: str, body: Any) -> bool:
        with self._cv:
            self.sent.append((how, kind, dict(body)))
            self._cv.notify_all()
        return True

    def send(self, kind: str, body: Any) -> bool:
        return self._put("send", kind, body)

    def queue(self, kind: str, body: Any) -> None:
        self._put("queue", kind, body)

    def wait(self, n: int) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: len(self.sent) >= n, WAIT_S)


def people() -> Any:
    def of_binding(provider: str, subject: str) -> Participant | None:
        if provider == "telegram" and subject == ADMIN_ID:
            return Participant(id=1, name="", roles=["admin"], bindings=[], chat=None)
        if provider == "telegram" and subject == USER_ID:
            return Participant(id=2, name="", roles=["user"], bindings=[], chat=None)
        return None
    found = fake(identity_api.Api, "identity.Api")
    found.answer_with("of_binding", of_binding)
    return found


class Rig:
    def __init__(self, *, share: int = 4, queue: int = 2, plugged: bool = True, opened: bool = True) -> None:
        self.t = T()
        self.disp = Dispatcher(classes=frozenset({CLASS}), primary=frozenset({CLASS}),
                               actor_rules={CLASS: ("telegram:", "adapter:", "cli:root")}, idem=MemoryIdem())
        self.disp.add("t", self.t)
        self.spy = Spy(self.disp)
        self.seat: Plug[Dispatcher | None] = Plug(None)
        if plugged:
            self.seat.plug(self.spy)                                               # type: ignore[arg-type]
        self.wire = Wire()
        self.halt = Halt()
        self.part = Part(channel=self.wire, identity=people(), seat=self.seat,     # type: ignore[arg-type]
                         halt=self.halt, share=share, queue=queue)
        if opened:
            self.part.opened(None)                                                 # type: ignore[arg-type]

    def call(self, req: Any, cid: str = CID) -> None:
        """Слово `call` — обработчиком части, как его зовёт очередь обработки сессии."""
        self.part.words()["call"]({"id": cid, "req": req if isinstance(req, str) else json.dumps(req)})

    def answer(self, n: int = 1) -> tuple[str, Any]:
        """n-й ответ: как ушёл (`send`/`queue`) и строка провода разобранной."""
        assert self.wire.wait(n), f"ответов {len(self.wire.sent)}, ждали {n}"
        how, kind, body = self.wire.sent[n - 1]
        assert kind == "ret"
        return how, json.loads(body["resp"])


def req(method: str, *, actor: str | None = ADMIN, idem: str | None = None, ident: int | None = 1) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if actor is not None:
        meta["actor"] = actor
    if idem is not None:
        meta["idem"] = idem
    out: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": {"@": meta} if meta else {}}
    if ident is not None:
        out["id"] = ident
    return out


__all__ = ["ADMIN", "ADMIN_ID", "CID", "Rig", "Spy", "T", "USER_ID", "WAIT_S", "Wire", "people", "req"]

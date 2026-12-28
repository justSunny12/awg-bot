"""Подставной агент для тестов бота: настоящий слушатель сокета (`UnixServer`) на временном пути, привет —
настоящий `Greeter` с заданными возможностями, договоры модулей — `tests5.kit.neighbour.fake(Api)`.

    agent = Agent(path, caps=("server", "access"))
    agent.module("access", access_api.Api).answer("whoami", who)
    await agent.start()
    …
    await agent.stop()           # и снова `start()` — агент перезапущен на том же сокете

Что видит тест: кто звал какую операцию (`actors` — пары «операция, актор», в порядке прихода), какие ключи
действий пришли (`keys` — `актор|ключ`, как их видит диспетчер), сколько пачек, какого размера и с каким
сроком (`batches`, `batch_dls`), какими строками провода пришли вызовы (`lines_of`), запросы с адресатом (`targets` — операции и слоты по вызову крюка),
что бот ответил на `bot.identity` при каждом приветствии (`named`). Ключи держит `MemoryIdem` — повтор под тем
же ключом получает прежний исход, а подставной модуль второй раз не зовётся. Класс соединения — `bot` для своего
uid (бот в тесте — тот же процесс); правила акторов и доли потоков — те же, что у агента (`agent/serve.py`).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import os
import shutil
import tempfile
import threading
from typing import Any, Awaitable, Callable, Iterator, Sequence

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.serve import ACTORS, SHARES
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Dispatcher, Op, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Request, Response
from awgbot.proto.hello import Greeter, Welcome
from awgbot.proto.idem import MemoryIdem, Outcome
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.transport.local import UnixServer
from awgbot.proto.transport.peer import Peer
from tests5.kit.neighbour import fake

LIMIT_S = 10.0
STALL_S = 0.05                    # сколько держится привет, которому не дают ответить


async def until(fact: Callable[[], bool], limit: float = LIMIT_S) -> None:
    """Ждать факта до предела провала."""
    for _ in range(int(limit / 0.01)):
        if fact():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("факт не наступил")


@pytest.fixture
def sockdir() -> Iterator[str]:
    here = tempfile.mkdtemp(prefix="awg", dir="/tmp")            # путь сокета короче предела AF_UNIX
    try:
        yield here
    finally:
        shutil.rmtree(here, ignore_errors=True)


def serving(api: type, module: str, target: Any) -> Any:
    """Исполнитель договора для диспетчера поверх подставного соседа: методы с подписью договора."""
    members: dict[str, Any] = {}
    for name, fn in ops_of(api, module).items():
        def make(name: str = name, fn: Callable[..., Any] = fn) -> Callable[..., Any]:
            @functools.wraps(fn)
            def method(self: Any, *args: Any, **kwargs: Any) -> Any:
                return getattr(target, name)(*args, **kwargs)
            return method
        members[name] = make()
    return type(f"Serving{api.__name__}", (), members)()


class _Keys(MemoryIdem):
    def __init__(self, seen: list[str]) -> None:
        super().__init__()
        self._seen = seen

    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        self._seen.append(key)
        return super().begin(scope, key, print_)


class _Greeter(Greeter):
    """Привет агента; `refuse_v` — отвечать отказом `version` с этим значением версии; `stall` — не отвечать,
    пока событие не поставят."""

    def __init__(self, caps: tuple[str, ...]) -> None:
        super().__init__("agent", parts={"bot": frozenset({"bot"})}, caps=caps)
        self.refuse_v: str | None = None
        self.stall: threading.Event | None = None
        self.tries = 0

    def greet(self, session: Session, params: Any) -> Welcome:
        self.tries += 1
        if self.stall is not None:
            self.stall.wait(STALL_S)           # привет исполняет цикл событий: пока он держится, цикл стоит
        if self.refuse_v is not None:
            raise ApiError("version", {"v": self.refuse_v, "build": "b" * 12})
        return super().greet(session, params)


class _Dispatcher(Dispatcher):
    def __init__(self, batches: list[int], dls: list[int | None], lines: list[tuple[str, ...]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._batches = batches
        self._dls = dls
        self._lines = lines
        self._inside = threading.local()

    @contextlib.contextmanager
    def _line(self, reqs: Sequence[Request]) -> Iterator[None]:
        """Строка провода — внешний вызов: пачка исполняет свои запросы тем же `handle`, пересланное шлюзу — тоже."""
        if getattr(self._inside, "line", False):
            yield
            return
        self._lines.append(tuple(r.method for r in reqs))
        self._inside.line = True
        try:
            yield
        finally:
            self._inside.line = False

    def handle(self, session: Session, req: Request, fds: Sequence[int] = ()) -> tuple[Response | None, list[int]]:
        with self._line([req]):
            return super().handle(session, req, fds)

    def handle_batch(self, session: Session, reqs: Sequence[Request]) -> list[Response]:
        self._batches.append(len(reqs))
        self._dls.append(reqs[0].meta.dl if reqs else None)
        with self._line(reqs):
            return super().handle_batch(session, reqs)


class Agent:
    def __init__(self, path: str, *, caps: tuple[str, ...] = ("server",)) -> None:
        self.path = path
        self.greeter = _Greeter(caps)
        self.actors: list[tuple[str, str | None]] = []
        self.keys: list[str] = []
        self.batches: list[int] = []
        self.batch_dls: list[int | None] = []                    # срок, с которым пришла каждая пачка, мс
        self.lines: list[tuple[str, ...]] = []                   # строки провода: операции каждой, в порядке прихода
        self.targets: list[list[tuple[str, int | None]]] = []    # запросы с адресатом: по вызову крюка — операции и слоты
        self.named: list[Any] = []                               # ответ бота на `bot.identity` или его отказ
        self.peers: list[Peer] = []
        self._idem = _Keys(self.keys)
        self._modules: list[tuple[str, type, Any]] = []
        self._server: UnixServer | None = None
        self._asked: set[asyncio.Future[None]] = set()

    def module(self, name: str, api: type) -> Any:
        """Подставной модуль `name` по договору `api` (`fake(api)`): тест задаёт его ответы."""
        found = fake(api)
        self._modules.append((name, api, found))
        return found

    async def lines_of(self, act: Callable[[], Awaitable[Any]]) -> list[tuple[str, ...]]:
        """Строки провода, которых стоит действие человека, без порядка (чтения идут рядом): второй его раз — первый
        узнаёт ещё и самого человека; отметка «был» у каждого обновления своя и сюда не входит."""
        await act()
        self.lines.clear()
        await act()
        return sorted(one for one in self.lines if one != ("identity.seen",))

    def _authorize(self, session: Session, actor: str | None, op: Op) -> None:
        self.actors.append((op.name, actor))

    def _dispatcher(self) -> Dispatcher:
        out = _Dispatcher(self.batches, self.batch_dls, self.lines, classes=frozenset({"bot"}), primary=frozenset({"bot"}), greeter=self.greeter,
                          actor_rules={"bot": ACTORS["bot"]}, authorize=self._authorize, idem=self._idem,
                          forward=lambda session, actor, reqs, rid: self._forward(out, session, reqs))
        for name, api, found in self._modules:
            out.add(name, api, serving(api, name, found))
        return out

    def _forward(self, disp: Dispatcher, session: Session, reqs: Sequence[Request]) -> list[Response]:
        """Запросы с адресатом: записать операции и слоты, исполнить теми же подставными модулями без адресата."""
        self.targets.append([(r.method, r.meta.to) for r in reqs])
        plain = [dataclasses.replace(r, meta=dataclasses.replace(r.meta, to=None)) for r in reqs]
        if len(plain) == 1:
            resp, _ = disp.handle(session, plain[0])
            return [] if resp is None else [resp]
        return disp.handle_batch(session, plain)

    async def start(self) -> None:
        own = os.getuid()
        self._server = UnixServer(self.path, self._dispatcher(), part="agent",
                                  classify=lambda cred: "bot" if cred.uid == own else None,
                                  shares={"bot": SHARES["bot"]}, on_peer=self._up)
        await self._server.start()

    async def stop(self) -> None:
        if self._server is not None:
            await self._server.close()
            self._server = None
        if self._asked:
            await asyncio.wait(set(self._asked), timeout=LIMIT_S)

    def ui(self, peer: Peer | None = None) -> Any:
        """Заглушка порта интерфейса по соединению бота (как у агента: `remote(Ui, "bot", Bridge(…))`)."""
        held = peer if peer is not None else self.peers[-1]
        contract: Any = telegram_api.Ui
        return remote(contract, "bot", Bridge(held, asyncio.get_running_loop(), via="bot"))

    async def _up(self, peer: Peer) -> None:
        self.peers.append(peer)
        stub = self.ui(peer)

        def ask() -> None:                                       # как `Seat`: спросить, кто бот, — в потоке
            try:
                self.named.append(stub.identity())
            except ApiError as e:
                self.named.append(e)

        run = asyncio.ensure_future(asyncio.to_thread(ask))
        self._asked.add(run)
        run.add_done_callback(self._asked.discard)


__all__ = ["Agent", "LIMIT_S", "serving", "sockdir", "until"]

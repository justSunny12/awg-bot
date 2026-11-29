"""agent.py — провод бота к агенту: одно соединение на процесс.

Соединение одно и долгоживущее: оно же исполняет порт интерфейса (`bot.*`: агент зовёт его по соединению бота,
которое представилось последним) и несёт все вызовы бота агенту — запросы мультиплексируются. С одним
соединением «последнее представившееся» и «единственное» совпадают: порт не скачет между соединениями.
Порвалось — новое с отступом от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST` со сдвигом, привет заново; агент на
привете снова спрашивает бота, кто он. Отказ `version` на привете — окно обновления: повтор тем же отступом,
строка журнала — раз на значение версии.

Роль установки — слово роли в возможностях привета (`server`, `gateway`): по нему бот выбирает набор маршрутов.
Слова нет или оно сменилось у переподключения — бот этой установке не годится: выход с кодом 1 (юнит
перезапустит его, и он соберётся заново по новому привету).

Вызов — `link.of(Api, "модуль").операция(…)`: синхронный вызов транспорта идёт в нити через пережидание соседа
(`Patient`: окно перезапуска агента до `LOCAL_RIDE`; соединения нет — для него это отказ соединения, и вызов
ждёт следующей пробы). Актор — из контекста `acting`: человек обновления `telegram:<id>` или цикл бота
`adapter:telegram` (по умолчанию). Ключ действия — по обновлению: `cb:<id нажатия>:<n>` / `msg:<чат>:<номер>:<n>`,
`n` — порядковый номер действия в обработке обновления. Повтор доставки того же обновления проходит тот же путь
и получает те же ключи — агент отдаёт прежний исход, а не исполняет второй раз; поэтому порядок действий
обработчика детерминирован. `identity.seen`, `updates.alive` и действия циклов — без ключа и номера не
занимают: их повтор безвреден по договору.

Пачка — `await link.batch(a.op.call(…), b.op.call(…))`: одна строка провода текущим соединением, только чтения
(у действия в пачке ключа нет), ответы по порядку, на месте отказа — его `RemoteError`.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Final, Iterator, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.common import backoff, timeouts
from awgbot.proto.client import Call, aremote
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.ops import kind_of, wire_ops
from awgbot.proto.transport.base import BatchCall, Result
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.transport.local import AGENT_SOCK, connect_unix
from awgbot.proto.transport.patient import Patient
from awgbot.proto.transport.peer import Peer

log = logging.getLogger("awgbot.bot.agent")

PART: Final = "bot"
VIA: Final = "agent"
PORT: Final = "bot"                      # имя порта интерфейса на проводе: агент зовёт `bot.<операция>`
ROLES: Final = ("server", "gateway")     # слово роли в возможностях привета агента
SELF: Final = "adapter:telegram"         # актор циклов бота
ACTORS: Final = ("telegram:", "adapter:")
KEYLESS: Final = frozenset({"identity.seen", "updates.alive"})
SHARES: Final[Mapping[str, int]] = {"agent": 2}
_NOT_RUN: Final = frozenset({"connect", "unsent"})              # агент запрос не исполнял


@dataclass
class _Turn:
    """Обработка одного обновления: префикс ключа и сколько действий уже названо."""
    prefix: str
    n: int = 0


_actor: contextvars.ContextVar[str] = contextvars.ContextVar("awgbot_bot_actor", default=SELF)
_turn: contextvars.ContextVar[_Turn | None] = contextvars.ContextVar("awgbot_bot_turn", default=None)
_key: contextvars.ContextVar[str | None] = contextvars.ContextVar("awgbot_bot_key", default=None)


def pressed(callback: str) -> str:
    """Префикс ключей нажатия: `cb:<id нажатия>`."""
    return f"cb:{callback}"


def written(chat: int, message: int) -> str:
    """Префикс ключей сообщения: `msg:<чат>:<номер>`."""
    return f"msg:{chat}:{message}"


@contextlib.contextmanager
def acting(actor: str, update: str | None = None) -> Iterator[None]:
    """Вызовы внутри — от имени `actor` (`telegram:<id>`, `adapter:<имя>`); `update` — префикс ключей действий
    обновления (`pressed`, `written`), без него действия — без ключа (циклы)."""
    if not actor.startswith(ACTORS) or actor in ACTORS:
        raise ValueError(f"actor {actor!r}")
    said = _actor.set(actor)
    turn = _turn.set(_Turn(update) if update is not None else None)
    try:
        yield
    finally:
        _turn.reset(turn)
        _actor.reset(said)


def _next_key() -> str | None:
    turn = _turn.get()
    if turn is None:
        return None
    turn.n += 1
    return f"{turn.prefix}:{turn.n}"


def _keyed(method: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Действие под ключом обновления: ключ берётся при вызове, в порядке вызовов, и уходит в нить
    вместе с контекстом."""
    async def call(*args: Any, **kwargs: Any) -> Any:
        token = _key.set(_next_key())
        try:
            return await method(*args, **kwargs)
        finally:
            _key.reset(token)

    for attr in ("__name__", "__qualname__", "__doc__", "__signature__", "call"):
        setattr(call, attr, getattr(method, attr))
    return call


class _Wire:
    """`Caller` над текущим соединением: соединения нет — отказ соединения (его пережидает `Patient`)."""

    def __init__(self, link: Link) -> None:
        self._link: Final = link

    @property
    def via(self) -> str:
        return VIA

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        held = self._link.held()
        if held is None:
            raise RemoteError("unavailable", {"why": "connect"}, via=VIA)
        return held.call(method, params, actor=actor, idem=idem if idem is not None else _key.get(), dl=dl, fds=fds)


class Link:
    """Соединение бота с агентом. `port` — исполнитель порта интерфейса (`bot/api.py` `Port`); `pause` — отступ
    переподключения (первый, последний); `clock`, `sleep` — часы пережидания вызовов."""

    def __init__(self, port: telegram_api.Ui, *, path: str = AGENT_SOCK,
                 pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self._path: Final = path
        self._first, self._last = pause
        self._own: Final = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
        contract: Any = telegram_api.Ui                          # порт — протокол, `add` ждёт класс
        self._own.add(PORT, contract, port, only=frozenset({"identity", "getme"}))
        self._patient: Final = Patient(_Wire(self), clock=clock, sleep=sleep)
        self._peer: Peer | None = None
        self._bridge: Bridge | None = None
        self._serving: asyncio.Task[None] | None = None
        self._keeper: asyncio.Task[None] | None = None
        self._up: asyncio.Event | None = None
        self._exit: asyncio.Future[int] | None = None
        self._role = ""
        self._said: set[tuple[str, str]] = set()                 # отказы привета, уже названные в журнале
        self._closing = False

    @property
    def role(self) -> str:
        return self._role

    def held(self) -> Bridge | None:
        """Мост к текущему соединению; `None` — соединения нет (или оно уже закрыто)."""
        peer, bridge = self._peer, self._bridge
        return bridge if peer is not None and not peer.closed else None

    # ── жизнь соединения ─────────────────────────────────────────────────────
    async def start(self) -> str:
        """Соединиться и представиться (агента нет — ждать его с отступом); слово роли — ответ. Слова роли
        нет — `SystemExit(1)`."""
        loop = asyncio.get_running_loop()
        self._up, self._exit = asyncio.Event(), loop.create_future()
        role = await self._connect()
        if role is None:
            raise SystemExit(1)
        self._keeper = asyncio.ensure_future(self._keep())
        return role

    async def ended(self) -> int:
        """Код выхода, когда соединение больше не восстановить (роль пропала или сменилась)."""
        assert self._exit is not None, "start() first"
        return await asyncio.shield(self._exit)

    async def close(self) -> None:
        """Закрыть соединение и дождаться его задач."""
        self._closing = True
        if self._keeper is not None:
            self._keeper.cancel()
            await asyncio.gather(self._keeper, return_exceptions=True)
        serving = self._serving
        self._drop()
        if serving is not None:
            await asyncio.gather(serving, return_exceptions=True)

    def _drop(self) -> None:
        if self._peer is not None:
            self._peer.shut()
        self._peer = self._bridge = None
        if self._up is not None:
            self._up.clear()

    async def _connect(self) -> str | None:
        delay = self._first
        while True:
            got = await self._attempt()
            if got is not None:
                break
            await asyncio.sleep(backoff.jitter(delay))
            delay = min(self._last, delay * 2)
        peer, task, role = got
        if role not in ROLES or (self._role and role != self._role):
            log.error("агент не назвал роль установки, которую знает бот (%s; была %s) — выход",
                      role or "нет", self._role or "нет")
            peer.shut()
            await asyncio.gather(task, return_exceptions=True)
            return None
        self._said.clear()
        self._role, self._peer, self._serving = role, peer, task
        self._bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)
        assert self._up is not None
        self._up.set()
        log.info("соединение с агентом установлено, роль %s", role)
        return role

    async def _attempt(self) -> tuple[Peer, asyncio.Task[None], str] | None:
        try:
            peer, task = await connect_unix(self._path, part=PART, via=VIA, dispatcher=self._own, shares=SHARES,
                                            peer_class="agent")
        except RemoteError as e:
            if self._new(e.name, str(e.data.get("why", ""))):
                log.warning("агента нет на сокете (%s) — жду", e.name)
            return None
        try:
            welcome = await peer.hello()
        except RemoteError as e:
            peer.shut()
            await asyncio.gather(task, return_exceptions=True)
            if e.name == "version":
                v, build = str(e.data.get("v", "")), str(e.data.get("build", ""))
                if self._new("version", f"{v}/{build}"):
                    log.warning("версия агента %s (%s) не совпала с версией бота — жду обновления", v, build)
            elif self._new(e.name, str(e.data.get("why", ""))):
                log.warning("агент не принял привет (%s %s) — повтор", e.name, e.data.get("why", ""))
            return None
        return peer, task, next((word for word in welcome.caps if word in ROLES), "")

    def _new(self, kind: str, value: str) -> bool:
        """Отказ ещё не назван в журнале с последнего установленного соединения: одна строка на значение, а не на
        попытку."""
        if (kind, value) in self._said:
            return False
        self._said.add((kind, value))
        return True

    async def _keep(self) -> None:
        assert self._exit is not None
        while not self._closing:
            if self._serving is not None:
                await asyncio.gather(self._serving, return_exceptions=True)
            self._drop()
            if self._closing:
                return
            log.warning("соединение с агентом закрылось — переподключаюсь")
            await asyncio.sleep(backoff.jitter(self._first))
            if await self._connect() is None:
                self._exit.set_result(1)
                return

    # ── вызовы ───────────────────────────────────────────────────────────────
    def of(self, api: Any, module: str) -> Any:
        """Асинхронная заглушка договора `api` модуля `module` у агента: актор — из контекста, действия
        обновления — под его ключами."""
        base = aremote(api, module, self._patient, actor=_actor.get)
        members: dict[str, Any] = {}
        for name, fn in wire_ops(api, module).items():
            method = getattr(base, name)
            keyed = kind_of(fn) == "act" and f"{module}.{name}" not in KEYLESS
            members[name] = staticmethod(_keyed(method) if keyed else method)
        return type(f"Agent{api.__name__}", (), members)()

    async def batch(self, *calls: Call) -> list[Any]:
        """Пачка чтений одной строкой; на месте отказа — его `RemoteError`. Соединения нет — ждать его не
        дольше `LOCAL_RIDE` и срока пачки, иначе `unavailable{why: absent}`."""
        for one in calls:
            if one.kind != "read":
                raise ValueError(f"{one.op}: no actions in a batch")
        if not calls:
            return []
        dl = max(one.dl for one in calls)
        wire: list[BatchCall] = [(one.op, one.params) for one in calls]
        loop = asyncio.get_running_loop()
        until = loop.time() + min(timeouts.LOCAL_RIDE, dl / 1000)
        while True:
            peer = self._peer
            if peer is None or peer.closed:
                assert self._up is not None, "start() first"
                self._up.clear()                                 # закрытое ещё не убрано: ждать нового
                await self._wait_up(until)
                continue
            try:
                got = await peer.call_batch(wire, actor=_actor.get(), dl=dl)
            except RemoteError as e:
                if e.name == "unavailable" and e.data.get("why") in _NOT_RUN and peer.closed:
                    continue                                     # не ушла в оборванное соединение — новым
                raise e if e.via == VIA else RemoteError.of(e, VIA) from None
            return [x if isinstance(x, RemoteError) else one.result(x, VIA) for one, x in zip(calls, got)]

    async def _wait_up(self, until: float) -> None:
        assert self._up is not None
        left = until - asyncio.get_running_loop().time()
        if left > 0:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._up.wait(), left)
            if self._up.is_set():
                return
        raise RemoteError("unavailable", {"why": "absent"}, via=VIA)


__all__ = ["ACTORS", "KEYLESS", "Link", "PART", "PORT", "ROLES", "SELF", "VIA", "acting", "pressed", "written"]

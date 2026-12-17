"""agent.py — провод бота к агенту: одно соединение на процесс.

Соединение одно и долгоживущее: оно же исполняет порт интерфейса (`bot.*`: агент зовёт его по соединению бота,
которое представилось последним) и несёт все вызовы бота агенту — запросы мультиплексируются. С одним
соединением «последнее представившееся» и «единственное» совпадают: порт не скачет между соединениями.
Порвалось — новое с отступом от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST` со сдвигом, привет заново; агент на
привете снова спрашивает бота, кто он. На каждом удачном привете зовутся крюки `on_connect`: пока соединения
не было, агент мог сменить то, что бот держит в памяти (права людей, пояс показа). Отказ `version` на привете — окно обновления: повтор тем же отступом,
строка журнала — раз на значение версии. Непредвиденный сбой задачи соединения — выход с кодом 1: держать бота
без соединения хуже, чем дать юниту его перезапустить.

Роль установки — слово роли в возможностях привета (`server`, `gateway`): по нему бот выбирает набор маршрутов.
Слова нет или оно сменилось у переподключения — бот этой установке не годится: выход с кодом 1 (юнит
перезапустит его, и он соберётся заново по новому привету).

Вызов — `link.of(Api, "модуль").операция(…)`: синхронный вызов транспорта идёт в нити. Соединения нет — вызов
ждёт его поднятия, но не дольше `LOCAL_RIDE` (окно перезапуска агента) и своего срока; одно правило у одиночного
вызова и у пачки, и первый же вызов после возврата связи проходит. Запрос, чья запись в соединение не удалась
(`unavailable{write}`), агент не получал — он повторяется новым соединением с тем же ключом в пределах срока;
прочие отказы — как есть. После `close()` вызовы отказывают сразу (`unavailable{closing}`).

Актор — из контекста `acting`: человек обновления `telegram:<id>` или цикл бота `adapter:telegram` (`SELF`).
Умолчания нет: чтение вне `acting` уходит без актора — агент отвергает (`denied{actor}`); действие вне `acting`
или после конца обновления — `ValueError` до провода: права цикла не достаются коду, который забыл назвать, от
чьего имени действует. Чтения — от любого актора; действие от имени человека — только внутри обработки его
обновления (`acting` с `update`): без ключа повтор доставки исполнил бы его второй раз. Задача, порождённая в
обработке, наследует её контекст, но после выхода из `acting` действовать от человека уже не может — иначе
номер её ключа зависел бы от расписания задач. Циклы бота действуют от `SELF`. Ключ действия — по обновлению:
`cb:<id нажатия>:<n>` / `msg:<бот>:<чат>:<номер>:<n>`, `n` — порядковый номер действия в обработке обновления.
Номер сообщения уникален лишь в чате одного бота: после смены токена новый бот начинает свои номера, и без
номера бота его сообщение получило бы прежний исход чужого. Id нажатия Telegram даёт уникальным сам. Повтор
доставки того же обновления проходит тот же путь и получает те же ключи — агент отдаёт прежний исход, а не
исполняет второй раз; поэтому порядок действий обработчика детерминирован. `identity.seen`, `updates.alive` и
действия циклов — без ключа и номера не занимают: их повтор безвреден по договору.

Пачка — `await link.batch(a.op.call(…), b.op.call(…))`: одна строка провода текущим соединением, только чтения
класса «чтение» (у действия в пачке ключа нет, ожидание держало бы всю строку), ответы по порядку, на месте
отказа — его `RemoteError`.

Нажатие во вкладке шлюза исполняет агент шлюза: заглушка `link.of(Api, "модуль", to=слот)` и пачка
`link.batch(…, to=слот)` несут адресат в конверте (`frame.Meta.to`), агент сервера отдаёт запрос шлюзу слота. Ключ,
актор и сроки — те же; отказы канала — `unavailable{via: gateway, why}` от агента.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Final, Iterator, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.common import backoff, timeouts
from awgbot.proto.client import Call, aremote
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError, clip
from awgbot.proto.ops import kind_of, wire_ops
from awgbot.proto.transport.base import BatchCall, Result
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.transport.local import AGENT_SOCK, connect_unix
from awgbot.proto.transport.peer import Peer
from awgbot.proto.types import SHAPES, Actor

log = logging.getLogger("awgbot.bot.agent")

PART: Final = "bot"
VIA: Final = "agent"
PORT: Final = "bot"                      # имя порта интерфейса на проводе: агент зовёт `bot.<операция>`
ROLES: Final = ("server", "gateway")     # слово роли в возможностях привета агента
SELF: Final = "adapter:telegram"         # актор циклов бота — единственный адаптер этого процесса
KEYLESS: Final = frozenset({"identity.seen", "updates.alive"})
SHARES: Final[Mapping[str, int]] = {"agent": 2}
# операции порта, которые исполняет бот (`bot/api.py`): весь порт `Ui` — перечнем, чтобы новая операция договора
# не стала исполняемой молча
SERVED: Final = frozenset({"identity", "getme", "ui_export", "ui_import"})
_READ_MS: Final = timeouts.CLASS_MS["read"]


@dataclass
class _Turn:
    """Обработка одного обновления: префикс ключа, сколько действий уже названо и закончена ли она.
    `closed` ставит выход из `acting`: копия контекста у порождённой задачи держит тот же объект, а сброс
    переменной до неё не доходит."""
    prefix: str
    n: int = 0
    closed: bool = False


_actor: contextvars.ContextVar[str | None] = contextvars.ContextVar("awgbot_bot_actor", default=None)
_turn: contextvars.ContextVar[_Turn | None] = contextvars.ContextVar("awgbot_bot_turn", default=None)
_key: contextvars.ContextVar[str | None] = contextvars.ContextVar("awgbot_bot_key", default=None)


def pressed(callback: str) -> str:
    """Префикс ключей нажатия: `cb:<id нажатия>`."""
    return f"cb:{callback}"


def written(bot: int, chat: int, message: int) -> str:
    """Префикс ключей сообщения: `msg:<бот>:<чат>:<номер>`; `bot` — номер бота из своего `getMe`
    (`UiPort.identity().bot_id`)."""
    return f"msg:{bot}:{chat}:{message}"


@contextlib.contextmanager
def acting(actor: str, update: str | None = None) -> Iterator[None]:
    """Вызовы внутри — от имени `actor`: человек `telegram:<id>` или цикл бота `SELF`; другой формы и других
    адаптеров у бота нет — `ValueError` до вызова. `update` — префикс ключей действий обновления (`pressed`,
    `written`), без него действия — без ключа и только от `SELF` (циклы): действие человека вне его обновления —
    `ValueError` при вызове, до провода. Чтения — от любого актора."""
    if not SHAPES[Actor](actor) or not (actor.startswith("telegram:") or actor == SELF):
        raise ValueError(f"actor {actor!r}")
    said = _actor.set(actor)
    own = _Turn(update) if update is not None else None
    turn = _turn.set(own)
    try:
        yield
    finally:
        if own is not None:
            own.closed = True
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
    вместе с контекстом. Человек действует только под ключом своего обновления: без ключа повтор доставки
    исполнил бы действие дважды, поэтому вне обновления и после его конца — отказ до провода."""
    async def call(*args: Any, **kwargs: Any) -> Any:
        actor = _actor.get()
        turn = _turn.get()
        if actor != SELF and (turn is None or turn.closed):
            raise ValueError(f"unkeyed act {actor!r}")
        token = _key.set(_next_key())
        try:
            return await method(*args, **kwargs)
        finally:
            _key.reset(token)

    for attr in ("__name__", "__qualname__", "__doc__", "__signature__", "call"):
        setattr(call, attr, getattr(method, attr))
    return call


def _unsent(e: RemoteError) -> bool:
    """Запись в соединение не удалась: агент запроса не получал, повтор безопасен (действие — под ключом)."""
    return e.name == "unavailable" and e.data.get("why") == "write"


class _Wire:
    """`Caller` над текущим соединением: ждёт его поднятия и повторяет неотправленное (`Link._held`)."""

    def __init__(self, link: Link, to: int | None = None) -> None:
        self._link: Final = link
        self._to: Final = to

    @property
    def via(self) -> str:
        return VIA

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        limit = timeouts.call_ms(dl) / 1000
        began = time.monotonic()
        until = began + limit
        key = idem if idem is not None else _key.get()
        while True:
            _, bridge = self._link.held_or_wait(method, began + min(self._link.ride, limit))
            left = max(0.001, until - time.monotonic())             # срок — на вызов целиком, вместе с ожиданием
            try:
                return bridge.call(method, params, actor=actor, idem=key, dl=int(left * 1000) or 1, fds=fds,
                                   to=self._to)
            except RemoteError as e:
                if not _unsent(e) or time.monotonic() >= until:
                    raise


class Link:
    """Соединение бота с агентом. `port` — исполнитель порта интерфейса (`bot/api.py` `UiPort`); `pause` — отступ
    переподключения (первый, последний); `ride` — сколько вызов ждёт поднятия соединения, считая от разрыва."""

    def __init__(self, port: telegram_api.Ui, *, path: str = AGENT_SOCK,
                 pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
                 ride: float = timeouts.LOCAL_RIDE) -> None:
        self._path: Final = path
        self._first, self._last = pause
        self.ride: Final = float(ride)
        self._own: Final = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
        contract: Any = telegram_api.Ui                          # порт — протокол, `add` ждёт класс
        self._own.add(PORT, contract, port, only=SERVED)
        self._wire: Final = _Wire(self)
        self._stubs: dict[tuple[type, str, int | None], Any] = {}
        # соединение меняет цикл событий, а ждут его нити вызовов: под замком — пара «соединение, мост» и флаг
        # «поднято»; замок не держится через `await`
        self._lock: Final = threading.Lock()
        self._ready: Final = threading.Event()
        # момент разрыва (`time.monotonic`); `None` — соединение есть. Окно ожидания — от него, а не от вызова:
        # пока агента нет долго (обновление), нажатие отказывает сразу, а не держит нить бота окно за окном
        self._lost: float | None = None
        self._peer: Peer | None = None
        self._bridge: Bridge | None = None
        self._serving: asyncio.Task[None] | None = None
        self._keeper: asyncio.Task[None] | None = None
        self._exit: asyncio.Future[int] | None = None
        self._role = ""
        self._said: set[tuple[str, str]] = set()                 # отказы привета, уже названные в журнале
        self._closing = False
        self._hooks: list[Callable[[], None]] = []

    def on_connect(self, hook: Callable[[], None]) -> None:
        """Звать `hook` на каждом удачном привете (и первом): сбросить то, что могло устареть без связи."""
        self._hooks.append(hook)

    @property
    def role(self) -> str:
        return self._role

    def held(self) -> Bridge | None:
        """Мост к текущему соединению; `None` — соединения нет (или оно уже закрыто)."""
        got = self._current()
        return got[1] if got is not None else None

    def _current(self) -> tuple[Peer, Bridge] | None:
        with self._lock:
            peer, bridge = self._peer, self._bridge
            if peer is not None and bridge is not None and not peer.closed:
                return peer, bridge
            if not self._closing:
                self._ready.clear()                              # закрытое ещё не убрано: ждать следующего
            return None

    def held_or_wait(self, method: str, until: float) -> tuple[Peer, Bridge]:
        """Текущее соединение; нет — ждать его поднятия до `until` (`time.monotonic`), иначе
        `unavailable{absent}`, но не дольше `ride` от разрыва (разрыв старше — отказ сразу); после `close()` —
        сразу `unavailable{closing}`. Блокирует: из нити."""
        while True:
            if self._closing:
                raise RemoteError("unavailable", {"op": clip(method), "why": "closing"}, via=VIA)
            got = self._current()
            if got is not None:
                return got
            lost = self._lost
            left = (until if lost is None else min(until, lost + self.ride)) - time.monotonic()
            if left <= 0 or not self._ready.wait(left):
                if self._closing:
                    continue
                raise RemoteError("unavailable", {"op": clip(method), "why": "absent"}, via=VIA)

    # ── жизнь соединения ─────────────────────────────────────────────────────
    async def start(self) -> str:
        """Соединиться и представиться (агента нет — ждать его с отступом); слово роли — ответ. Слова роли
        нет — `SystemExit(1)`."""
        self._exit = asyncio.get_running_loop().create_future()
        with self._lock:
            if self._peer is None and self._lost is None:
                self._lost = time.monotonic()                    # соединения ещё не было: окно — от старта
        role = await self._connect()
        if role is None:
            raise SystemExit(1)
        self._keeper = asyncio.ensure_future(self._keep())
        return role

    async def ended(self) -> int:
        """Код выхода, когда соединение больше не восстановить (роль пропала или сменилась, сбой задачи)."""
        assert self._exit is not None, "start() first"
        return await asyncio.shield(self._exit)

    async def close(self) -> None:
        """Закрыть соединение и дождаться его задач; ждущие вызовы отказывают сразу."""
        with self._lock:
            self._closing = True
            self._ready.set()                                    # разбудить ждущих: они увидят закрытие
        if self._keeper is not None:
            self._keeper.cancel()
            await asyncio.gather(self._keeper, return_exceptions=True)
        serving = self._serving
        self._drop()
        if serving is not None:
            await asyncio.gather(serving, return_exceptions=True)

    def _drop(self) -> None:
        with self._lock:
            peer, self._peer, self._bridge = self._peer, None, None
            if peer is not None and self._lost is None:
                self._lost = time.monotonic()
            if not self._closing:
                self._ready.clear()
        if peer is not None:
            peer.shut()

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
        bridge = Bridge(peer, asyncio.get_running_loop(), via=VIA)
        with self._lock:
            self._role, self._peer, self._bridge, self._serving = role, peer, bridge, task
            self._lost = None
            self._ready.set()
        for hook in self._hooks:
            try:
                hook()
            except Exception:                                    # noqa: BLE001 — крюк не ломает соединение
                log.exception("крюк привета упал")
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
            await _shut(peer, task)
            if e.name == "version":
                v, build = str(e.data.get("v", "")), str(e.data.get("build", ""))
                if self._new("version", f"{v}/{build}"):
                    log.warning("версия агента %s (%s) не совпала с версией бота — жду обновления", v, build)
            elif self._new(e.name, str(e.data.get("why", ""))):
                log.warning("агент не принял привет (%s %s) — повтор", e.name, e.data.get("why", ""))
            return None
        except BaseException:                                    # отмена на привете: соединение не оставлять
            await _shut(peer, task)
            raise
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
        try:
            while not self._closing:
                if self._serving is not None:
                    await asyncio.gather(self._serving, return_exceptions=True)
                self._drop()
                if self._closing:
                    return
                log.warning("соединение с агентом закрылось — переподключаюсь")
                await asyncio.sleep(backoff.jitter(self._first))
                if await self._connect() is None:
                    self._ended(1)
                    return
        except asyncio.CancelledError:
            raise
        except Exception:                                        # noqa: BLE001 — без задачи соединения бот глух
            log.exception("сбой задачи соединения с агентом — выход")
            self._ended(1)

    def _ended(self, code: int) -> None:
        assert self._exit is not None
        if not self._exit.done():
            self._exit.set_result(code)

    # ── вызовы ───────────────────────────────────────────────────────────────
    def of(self, api: Any, module: str, *, to: int | None = None) -> Any:
        """Асинхронная заглушка договора `api` модуля `module` у агента: актор — из контекста, действия
        обновления — под его ключами. `to` — слот шлюза, чей агент исполняет вызовы (`None` — агент этой
        установки). Заглушка строится раз на договор, модуль и адресат."""
        known = self._stubs.get((api, module, to))
        if known is not None:
            return known
        base = aremote(api, module, self._wire if to is None else _Wire(self, to), actor=_actor.get)
        members: dict[str, Any] = {}
        for name, fn in wire_ops(api, module).items():
            method = getattr(base, name)
            keyed = kind_of(fn) == "act" and f"{module}.{name}" not in KEYLESS
            members[name] = staticmethod(_keyed(method) if keyed else method)
        stub = self._stubs[(api, module, to)] = type(f"Agent{api.__name__}", (), members)()
        return stub

    async def batch(self, *calls: Call, to: int | None = None) -> list[Any]:
        """Пачка чтений одной строкой; на месте отказа — его `RemoteError`. Действие или ожидание в пачке —
        `ValueError` до отправки. Соединения нет — ждать его, как одиночный вызов. `to` — слот шлюза, чей агент
        исполняет всю пачку (одним словом канала)."""
        for one in calls:
            if one.kind != "read" or one.dl > _READ_MS:
                raise ValueError(f"{one.op}: only plain reads in a batch")
        if not calls:
            return []
        limit = max(one.dl for one in calls) / 1000
        wire: list[BatchCall] = [(one.op, one.params) for one in calls]
        began = time.monotonic()
        until, ride = began + limit, began + min(self.ride, limit)
        while True:
            got = self._current()
            if got is None:
                got = await asyncio.to_thread(self.held_or_wait, "batch", ride)
            left = max(0.001, until - time.monotonic())
            try:
                answers = await got[0].call_batch(wire, actor=_actor.get(), dl=int(left * 1000) or 1, to=to)
            except RemoteError as e:
                if _unsent(e) and time.monotonic() < until:
                    continue                                     # строка не ушла: новым соединением
                raise e if e.via == VIA else RemoteError.of(e, VIA) from None
            return [x if isinstance(x, RemoteError) else one.result(x, VIA) for one, x in zip(calls, answers)]


async def _shut(peer: Peer, task: asyncio.Task[None]) -> None:
    peer.shut()
    await asyncio.gather(task, return_exceptions=True)


__all__ = ["KEYLESS", "Link", "PART", "PORT", "ROLES", "SELF", "SERVED", "VIA", "acting", "pressed", "written"]

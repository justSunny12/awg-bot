"""client.py — клиент агента в боте: договоры модулей сборки асинхронными заглушками.

`AgentClient.connect(transport)` шлёт агенту привет и узнаёт возможности
сборки (`caps`: шлюз, гостевой экземпляр, переезд, резервные копии, пара
серверов, слоты шлюзов). Атрибут клиента — модуль агента этой сборки
(`agent.devices`, `agent.mail`, на шлюзе `agent.gw`): методы — корутины с
подписью метода `Api` модуля, ответ — типы его договора. Модуля, которого в
сборке нет, у клиента нет и атрибута: обращение к нему — ошибка кода бота,
а не отказ агента.

Актор и ключ каждого вызова клиент берёт из области события (`ids.scope`):
обработчик их не передаёт. Пачка чтений одного экрана — `batch`.

Отказы. Агент отказал — `ApiError` с кодом и кодовыми словами (`denied`,
`failed{why}`, …); слов для человека здесь нет — их рисует сторона, которая
показывает. Агент не ответил (соединения нет, оборвалось, вышел срок ответа)
— `AgentDown`: другой вид, чтобы обработчик, разбирающий отказы агента, не
принял молчание агента за его ответ. Отказ агента помечен операцией, которой он
ответил (`refusal.tag`): по ней бот находит слова отказа.
"""
from __future__ import annotations

import asyncio
from typing import Any, Final, Iterable, Mapping, Protocol, Sequence

from awgbot.agent.access import api as access_api
from awgbot.agent.backups import api as backups_api
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw import api as gw_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve import api as reserve_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.users import api as users_api
from awgbot.bot.agent import batch as _batch
from awgbot.bot.agent import ids
from awgbot.bot.agent.refusal import tag
from awgbot.proto.client import Call, aremote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.hello import Welcome
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.base import BatchCall, Result

ADAPTER: Final = "telegram"                         # кем бот называет себя в привете

# Отказы самого транспорта: запрос не дошёл до агента или ответ не дошёл до бота. У отказа
# соседа агента (`unavailable` с `via`) этих слов нет — это ответ агента.
_DOWN_WHY: Final = frozenset({"connect", "unsent", "io", "absent"})


class AgentDown(Exception):
    """Агент не ответил: соединения нет, оборвалось или вышел срок ответа. `cause` — отказ
    транспорта как есть (код и кодовые слова — для журнала, не для человека). `screen` — экран
    реестра (вид, ссылка), который собирался, когда агент замолчал: его повторяет «🔄 Повторить»
    заглушки; не из реестра — `None`."""

    def __init__(self, cause: ApiError) -> None:
        super().__init__(cause.name)
        self.cause: Final = cause
        self.screen: tuple[str, int] | None = None


def down(error: ApiError) -> bool:
    """Отказ транспорта, а не ответ агента."""
    if "via" in error.data:
        return False
    why = error.data.get("why")
    return (error.name == "unavailable" and why in _DOWN_WHY) or (error.name == "timeout" and why == "io")


class Transport(Protocol):
    """Вызывающая сторона к агенту: вызов, пачка и привет (`InProc`, позже — сокет)."""

    @property
    def via(self) -> str:
        """Имя части исполнителя: оно стоит в отказах вызова."""

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result: ...

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                   dl: int | None = None) -> list[Any]: ...

    def hello(self, *, role: str = "", adapter: str = "") -> Welcome: ...


# (атрибут клиента, модуль на проводе, договор, нужна возможность, нельзя при возможности)
_Row = tuple[str, str, type, str, str]
_GATEWAY: Final[tuple[_Row, ...]] = (
    ("identity", "identity", identity_api.Api, "", ""),
    ("access", "access", access_api.Api, "", ""),
    ("gw", "gw", gw_api.Api, "", ""),
    ("eventq", "notify.eventq", eventq_api.Api, "", ""),
    ("settings", "settings", settings_api.Api, "", ""),
)
# порядок — как у сборки сервера; гостевой экземпляр sshd и файервол хоста не трогает — этих модулей у него нет
_SERVER: Final[tuple[_Row, ...]] = (
    ("identity", "identity", identity_api.Api, "", ""),
    ("access", "access", access_api.Api, "", ""),
    ("users", "users", users_api.Api, "", ""),
    ("devices", "devices", devices_api.Api, "", ""),
    ("blocks", "blocks", blocks_api.Api, "", ""),
    ("configs", "configs", configs_api.Api, "", ""),
    ("peers", "peers", peers_api.Api, "", ""),
    ("subscription", "subscription", subscription_api.Api, "", ""),
    ("mail", "notify.mail", mail_api.Api, "", ""),
    ("eventq", "notify.eventq", eventq_api.Api, "", ""),
    ("traffic", "traffic", traffic_api.Api, "", ""),
    ("resolver", "resolver", resolver_api.Api, "", ""),
    ("sshaccess", "sshaccess", sshaccess_api.Api, "", "guest"),
    ("health", "health", health_api.Api, "", ""),
    ("firewall", "firewall", firewall_api.Api, "", "guest"),
    ("migration", "migration", migration_api.Api, "migration", ""),
    ("backups", "backups", backups_api.Api, "backups", ""),
    ("updates", "updates", updates_api.Api, "", ""),
    ("reserve", "reserve", reserve_api.Api, "reserve", ""),
    ("routing", "routing", routing_api.Api, "", ""),
    ("settings", "settings", settings_api.Api, "", ""),
    ("slots", "slots", slots_api.Api, "slots", ""),
)


def modules_of(caps: Iterable[str]) -> dict[str, tuple[str, type]]:
    """Модули агента сборки с возможностями `caps`: атрибут клиента → (модуль на проводе, договор)."""
    have = frozenset(caps)
    table = _GATEWAY if "gateway" in have else _SERVER
    return {attr: (module, api) for attr, module, api, need, without in table
            if (not need or need in have) and not (without and without in have)}


class _Keyed:
    """Вызывающая сторона клиента: актор и ключ действия — из области события, отказ
    транспорта — `AgentDown`. Ключ получают только действия (`acts`)."""

    def __init__(self, inner: Transport) -> None:
        self._inner: Final = inner
        self.acts: set[str] = set()

    @property
    def via(self) -> str:
        return self._inner.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        if idem is None and method in self.acts:
            idem = ids.next_key()
        try:
            return self._inner.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
        except ApiError as e:
            if down(e):
                raise AgentDown(e) from None
            tag(e, method)
            raise

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                   dl: int | None = None) -> list[Any]:
        try:
            return self._inner.call_batch(calls, actor=actor, dl=dl)
        except ApiError as e:
            if down(e):
                raise AgentDown(e) from None
            raise


class AgentClient:
    """Модули агента сборки — асинхронными заглушками, атрибут на модуль (см. шапку)."""

    def __init__(self, transport: Transport, caps: Iterable[str]) -> None:
        """`caps` — возможности сборки из ответа на привет (`connect` берёт их сам)."""
        self.caps: Final = frozenset(caps)
        self._caller: Final = _Keyed(transport)
        self._table: Final = modules_of(self.caps)
        self._stubs: dict[str, Any] = {}

    @classmethod
    def connect(cls, transport: Transport) -> "AgentClient":
        """Привет агенту (синхронно: при сборке процесса, до цикла событий бота) и клиент
        с возможностями сборки из ответа."""
        try:
            welcome = transport.hello(adapter=ADAPTER)
        except ApiError as e:
            if down(e):
                raise AgentDown(e) from None
            raise
        return cls(transport, welcome.caps)

    @property
    def modules(self) -> frozenset[str]:
        """Атрибуты клиента — модули этой сборки."""
        return frozenset(self._table)

    def __getattr__(self, name: str) -> Any:
        table = self.__dict__.get("_table")
        if table is None or name not in table:
            raise AttributeError(f"у сборки агента нет модуля {name!r}")
        stub = self._stubs.get(name)
        if stub is None:
            module, api = table[name]
            ops = ops_of(api, module)
            self._caller.acts.update(f"{module}.{op}" for op, fn in ops.items() if kind_of(fn) == "act")
            stub = self._stubs.setdefault(name, aremote(api, module, self._caller, actor=ids.actor))
        return stub

    async def batch(self, *calls: Call, partial: bool = False) -> list[Any]:
        """Чтения одной пачкой — одна читающая транзакция агента: экран видит согласованный
        снимок. `calls` — `agent.<модуль>.<метод>.call(…)`. Отказ одного чтения — `ApiError`
        (первый по порядку); `partial=True` — отказ остаётся на месте ответа, прочие ответы
        возвращаются."""
        return await asyncio.to_thread(_batch.run, self._caller, calls, ids.actor(), partial)


__all__ = ["ADAPTER", "AgentClient", "AgentDown", "ApiError", "RemoteError", "Transport", "down", "modules_of"]

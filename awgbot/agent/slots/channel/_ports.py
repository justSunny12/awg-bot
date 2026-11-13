"""_ports.py — что слушателю канала нужно от прежнего слоя, кроме сервисов (`_services.py`).

Конверт канала, настройки установки, сборка резервной копии из частей, журнал
незнакомых видов, фасад маршрутизации и действия резерва — модули прежнего
слоя, которые агенту импортировать нельзя. Их отдаёт сборка на прежнем пути
(`awgbot/runtime/linkserver`) один раз при подъёме — самими модулями: атрибут
читается в момент вызова, и подмены атрибутов модуля в тестах доходят до тела.
Там же — сам пакет прежнего пути (`package`): крючки main, порт и адреса линка,
слушатель процесса живут на нём, их ставит main и подменяют тесты.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Protocol

from awgbot.agent.slots.channel._services import Rec

if TYPE_CHECKING:
    from awgbot.agent.slots.channel._server import Server


class Envelope(Protocol):
    """Конверт канала (`awgbot/util/gwlink.py`)."""
    PROTO: int
    PAD_DELTA: int
    PAD_SNAP: int
    CHUNK: int
    MAX_CHUNKS: int
    MAX_LINE: int
    ProtocolError: type[ValueError]

    def channel_key(self, link_privkey_b64: str) -> bytes: ...

    def new_nonce(self) -> bytes: ...

    def nonce_b64(self, nonce: bytes) -> str: ...

    def nonce_from(self, text: Any) -> bytes: ...

    def pack(self, key: bytes, kind: str, body: Rec | None = None, *, seq: int = 0, pad: int = 0,
             now: float | None = None, nonce: bytes = b"") -> bytes: ...

    def unpack(self, key: bytes, line: bytes | str, *, now: float | None = None, last_seq: int | None = None,
               nonce: bytes = b"") -> Rec: ...

    def tcp_keepalive(self, writer: asyncio.StreamWriter) -> bool: ...


class Conf(Protocol):
    """Настройки установки (`awgbot/common/config.py`) — читаются в момент вызова."""
    ROLE: str
    ROUTING_GW_INTERFACE: str
    INSTALLED_VERSION: str


class Settings(Protocol):
    def get_int(self, key: str, default: int = 0) -> int: ...


class Assembly(Protocol):
    """Сборка резервной копии из частей `rst_part`."""
    id: str
    name: str
    size: int
    done: bool
    parts: dict[int, bytes]

    def same(self, msg: Rec) -> bool: ...

    def add(self, msg: Rec) -> None: ...

    def blob(self) -> bytes: ...


class Relay(Protocol):
    """Резервная копия через шлюз (`awgbot/domain/backup/relay.py`)."""
    MIN_BYTES: int
    RelayError: type[ValueError]

    def Assembly(self, first: Rec) -> Assembly: ...  # noqa: N802 — класс модуля, зовётся как конструктор


class Pair(Protocol):
    """Общие правила каналов (`awgbot/util/pairproto.py`): незнакомый вид — в журнал раз за сессию."""
    def first_unknown(self, seen: set[str], kind: str) -> bool: ...


class Routing(Protocol):
    def link_handshake_age(self, iface: str = "") -> int | None: ...


class Reserve(Protocol):
    """Действия резерва по слову своего шлюза."""
    def run(self, actions: list[tuple[Any, ...]]) -> Awaitable[None]: ...


Hook = Callable[..., Awaitable[Any]]


class Package(Protocol):
    """Пакет прежнего пути: крючки ставит main, порт и адреса подменяют тесты."""
    _on_join: Hook | None
    _on_installed: Hook | None
    _on_restore: Hook | None
    _on_notes: Hook | None

    def channel_port(self) -> int: ...

    def vps_address(self, link_cidr: str) -> str: ...

    def gw_address(self, link_cidr: str) -> str: ...

    def current(self) -> Server | None: ...

    def ensure(self, services: Any) -> Awaitable[Any]:
        """Слушатель процесса — поднять или перевесить (смена ключей посреди перехода, слушатели, доставка)."""


@dataclass(frozen=True)
class Host:
    gwlink: Envelope
    config: Conf
    settings: Settings
    relay: Relay
    pair: Pair
    routing: Routing
    reserve: Reserve
    package: Package


_host: Host | None = None


def wire(h: Host) -> None:
    """Сборка на прежнем пути — один раз при подъёме пакета."""
    global _host
    _host = h


def host() -> Host:
    if _host is None:
        raise RuntimeError("слушатель канала не собран: модули прежнего слоя отдаёт awgbot.runtime.linkserver")
    return _host

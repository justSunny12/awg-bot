"""_ports.py — что клиенту канала нужно от прежнего слоя, кроме сервисов (`_services.py`).

Конверт канала, настройки установки, разброс переподключения, ключ из конфига
линка, журнал незнакомых видов, сборка резервной копии частями, отметка жизни
и окно сторожа обновления, срок «занят», финишер снятого
вопроса и действия гостевого канала — модули прежнего слоя, которые агенту
импортировать нельзя. Их отдаёт сборка на прежнем пути
(`awgbot/runtime/linkclient`) один раз при подъёме — самими модулями (атрибут
читается в момент вызова, и подмены атрибутов модуля в тестах доходят до тела)
или переходниками, которые берут модуль при вызове, как прежде. Там же — сам
пакет прежнего пути (`package`): крючки бота, адрес и порт сервера, задержки
переподключения и клиент процесса живут на нём, их ставит вход и подменяют
тесты.

Очередь событий установки — у агента прежнего объекта (`events_of`): итоги, о
которых клиент говорит сам (смена ключей линка, команда обновления), и вопросы
человеку, повисшие по слову сервера (`asked`), он выпускает в неё.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol, Sequence

from awgbot.agent.gw import _question
from awgbot.agent.gw.channel._services import Rec, Services
from awgbot.agent.gw.channel.common import log
from awgbot.agent.kernel.events import Emitter, LogEmitter


class Envelope(Protocol):
    """Конверт канала (`awgbot/util/gwlink.py`)."""
    PROTO: int
    PAD_DELTA: int
    PAD_SNAP: int
    CHUNK: int
    MAX_CHUNKS: int
    MAX_LINE: int
    CONNECT_S: int
    FIRST_LINE_S: int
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
    GW_LINK_CONF: str
    INSTALLED_VERSION: str
    BOT_TOKEN: str


class Backoff(Protocol):
    """Разброс пауз переподключения (`awgbot/util/backoff.py`)."""
    def backoff_delay(self, table: Sequence[float], attempt: int) -> float: ...


class Keys(Protocol):
    """Закрытый ключ из текста конфига линка (`awgbot/util/bundlecrypt.py`)."""
    def read_privkey(self, conf_text: str) -> str: ...


class Pair(Protocol):
    """Общие правила каналов (`awgbot/util/pairproto.py`): незнакомый вид — в журнал раз за сессию."""
    def first_unknown(self, seen: set[str], kind: str) -> bool: ...


class Relay(Protocol):
    """Резервная копия через шлюз (`awgbot/domain/backup/relay.py`)."""
    CAP: str
    RelayError: type[ValueError]

    def split(self, blob: bytes, name: str) -> list[Rec]: ...


class Marks(Protocol):
    """Отметки сторожа обновления (`awgbot/domain/selfupdate/marks.py`)."""
    def mark_alive(self, reason: str) -> bool: ...

    def guard_minutes(self) -> int: ...


class Fleet(Protocol):
    """Набор обновлений на шлюзе: срок «занят»."""
    def busy_wait_s(self) -> int: ...


class Texts(Protocol):
    """Финишер снятого вопроса: его текст под катом, причина жирным."""
    def stale_finisher(self, head: str, original: str) -> str: ...


class Guest(Protocol):
    """Действия гостевого канала шлюза (`awgbot/runtime/guestlink.py`)."""
    def run_actions(self, services: Services, actions: Any) -> Awaitable[None]: ...


Hook = Callable[..., Awaitable[Any]]


class Rand(Protocol):
    def uniform(self, a: float, b: float) -> float: ...


class Package(Protocol):
    """Пакет прежнего пути: крючки бота ставит вход, адрес, порт и задержки подменяют тесты."""
    _notify: Hook | None
    _edit: Hook | None
    _BACKOFF: tuple[int, ...]
    random: Rand

    def server_address(self) -> str: ...

    def server_port(self) -> int: ...

    def report_cfg_answer(self, services: Services, answer: Rec) -> Awaitable[None]: ...


@dataclass(frozen=True)
class Host:
    gwlink: Envelope
    config: Conf
    backoff: Backoff
    keys: Keys
    pair: Pair
    relay: Relay
    marks: Marks
    fleet: Fleet
    texts: Texts
    guest: Guest
    package: Package


_host: Host | None = None


def wire(h: Host) -> None:
    """Сборка на прежнем пути — один раз при подъёме пакета."""
    global _host
    _host = h


def host() -> Host:
    if _host is None:
        raise RuntimeError("канал шлюза не собран: модули прежнего слоя отдаёт awgbot.runtime.linkclient")
    return _host


def events_of(services: Services) -> Emitter:
    """Очередь событий установки: у агента прежнего объекта (один на экземпляр). У объекта
    без агента (собранного отдельно, подставного) очереди нет — выпуск строкой журнала."""
    events: Emitter | None = getattr(getattr(services, "agent", None), "events", None)
    return events if events is not None else LogEmitter()


def asked(services: Services, section: str) -> None:
    """Вопрос раздела повис по слову сервера и ждёт человека — событием очереди установки (зовётся
    в потоке: запись базы). У шлюза без бота (токена бота нет) — и строкой журнала, как прежде:
    ответ ждёт терминала."""
    _question.asked(events_of(services), section)
    if not host().config.BOT_TOKEN:
        log.info("канал линка: вопрос сервера AWG (%s) ждёт ответа на шлюзе — sudo awg-bot ask", section)

"""doc.py — документ конфигурации шлюза (слова `cfg` и `cfg_ack`): перечень разделов, их типы, сборка и
разбор тел.

Типы разделов одни и те же у сборщика (сервер, `slots/cfg`), проверки формы (`check.py`, `check_conf.py`),
отпечатка (`prints.py`) и применения (шлюз, `gw.cfg`). Раздел, которого у сервера нет, не едет — своё на шлюзе
не трогается. Содержание разделов `reserve` и `quorum` — правило резерва; здесь — форма.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.agent.wire.ident import Entry
from awgbot.proto.types import Max, Min

SectionName = Literal["server", "env", "link", "mail", "admin", "bot", "uplink", "reserve", "quorum"]
SECTIONS: Final[tuple[SectionName, ...]] = ("server", "env", "link", "mail", "admin", "bot", "uplink", "reserve",
                                            "quorum")    # порядок применения: администратор раньше бота
QuestionSection = Literal["uplink", "admin", "mail", "keep"]
QUESTION_SECTIONS: Final[tuple[QuestionSection, ...]] = ("uplink", "admin", "mail", "keep")   # очередь вопросов на шлюзе
EnvKey = Literal["CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                 "LINK_CHANNEL_PORT"]
ENV_KEYS: Final[tuple[EnvKey, ...]] = ("CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER",
                                       "PEER_LAN_NETS", "LINK_CHANNEL_PORT")   # все обязательны
MAIL_KEYS: Final = ("login", "password", "imap_host", "imap_port", "smtp_host", "smtp_port")
LINK_CONTRACT: Final = "1"                       # штамп «контракт линка N» — тот же, что у скрипта линка (сверяет тест)
ADAPTERS_MAX: Final = 4
BOT_PROVIDER: Final = "telegram"
CONF_MAX: Final = 16 * 1024
QUORUM_MEMBERS_MAX: Final = 64

Print = Annotated[str, Max(16)]                  # отпечаток раздела: 16 hex; пусто — заглушка (раздела нет, ящик не задан)
EnvPut = Mapping[EnvKey, str]                    # раздел env: ключ → значение строкой
ConfText = Annotated[str, Max(CONF_MAX)]


@dataclass(frozen=True)
class ServerSec:
    name: Annotated[str, Max(64)]                # [A-Za-z0-9._-]{1,64}


@dataclass(frozen=True)
class LinkConf:
    """Раздел `link`: текст конфига шлюзовой стороны линка (шлюз сверяет форму и берёт его целиком)."""
    conf: ConfText


@dataclass(frozen=True)
class UplinkConf:
    """Раздел `uplink`: конфиг аплинка устройства слота, его открытый ключ и прежний (окно переезда
    профилей; пусто — нет)."""
    conf: ConfText
    pubkey: Annotated[str, Max(44)]
    prev_pubkey: Annotated[str, Max(44)]


@dataclass(frozen=True)
class MailSec:
    """Раздел `mail` — ящик с паролем (секрет: в журнал не идёт)."""
    login: Annotated[str, Max(254)]
    password: Annotated[str, Max(512)]
    imap_host: Annotated[str, Max(253)]
    imap_port: Annotated[int, Min(1), Max(65535)]
    smtp_host: Annotated[str, Max(253)]
    smtp_port: Annotated[int, Min(1), Max(65535)]


@dataclass(frozen=True)
class BotSec:
    """Раздел `bot`: `p` — поставщик («telegram») и токен; `p` пусто — шлюз без бота."""
    p: Literal["telegram", ""]
    token: Annotated[str, Max(128)] = ""


@dataclass(frozen=True)
class ReserveSection:
    """Раздел `reserve` (содержание — правило резерва): адрес и состояние резерва для шлюза, его линк к зоне
    второго сервера."""
    self: Annotated[str, Max(253)]
    state: Annotated[str, Max(16)]
    move: int
    name: Annotated[str, Max(64)]
    slot: int
    record: Annotated[str, Max(253)]
    peer_host: Annotated[str, Max(253)]
    chan: int
    tg: bool
    peer_name: Annotated[str, Max(64)]
    link: LinkConf


@dataclass(frozen=True)
class QuorumPoint:
    x: int
    y: Annotated[str, Max(64)]
    q_gen: int
    qf: Annotated[str, Max(64)]                  # отпечаток многочлена


@dataclass(frozen=True)
class QuorumSection:
    """Раздел `quorum` (содержание — правило резерва): лидер, поколение, состав, порог, порт, эпоха, зонды
    (`h` — к серверу, `r` — к клону), точка шлюза, сроки."""
    l: Annotated[str, Max(1)]
    g: int
    members: tuple[Annotated[str, Max(4)], ...]
    t: int
    port: int
    e: int
    probes: Mapping[Literal["h", "r"], ConfText]
    point: QuorumPoint
    timing: Mapping[Annotated[str, Max(24)], int]


@dataclass(frozen=True)
class Doc:
    """Документ целиком: поколение, отпечаток, разделы, которые едут."""
    gen: int
    hash: Print
    server: ServerSec | None = None
    env: EnvPut | None = None
    link: LinkConf | None = None
    mail: MailSec | None = None
    admin: tuple[Entry, ...] | None = None       # описатель администратора (`wire/ident`)
    bot: BotSec | None = None
    uplink: UplinkConf | None = None
    reserve: ReserveSection | None = None
    quorum: QuorumSection | None = None


@dataclass(frozen=True)
class Ack:
    """Ответ шлюза `cfg_ack`: применённое, ждущее человека и отклонённое (раздел → отпечаток серверного
    значения), не применившееся (раздел или «*» — документ целиком → причина семейства `cfg`), `retry` —
    временный отказ: сервер повторит."""
    gen: int
    hash: Print
    applied: tuple[SectionName, ...]
    wait: Mapping[SectionName, Print]
    declined: Mapping[SectionName, Print]
    failed: Mapping[SectionName | Literal["*"], Reason]
    retry: bool = False


def build(doc: Doc) -> dict[str, Json]:
    """Тело слова `cfg` (разделы `None` не едут)."""
    ...


def parse(body: Mapping[str, Json]) -> Doc:
    """Принятое тело — в документ: только известные разделы и ключи, строки с потолком. Значения проверяет
    `check.check_doc` отдельно."""
    ...


def ack_build(ack: Ack) -> dict[str, Json]:
    ...


def ack_parse(body: Mapping[str, Json]) -> Ack:
    """Только известные разделы, отпечатки — hex, причины — `reasons.parse_reason("cfg", …)`."""
    ...

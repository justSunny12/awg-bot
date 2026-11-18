"""_pair.py — ресурсы раздела без пары и пары: сервер без пары, пара и связь, направления, страховка второго
сервера. Импорт — через `reserve.res.model`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.reserve.model import Count, Host, PeerName, Version
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Bytes, Max, Moment, Port


@dataclass(frozen=True)
class Seen:
    """Сколько голосующих видят бот (`y`) из скольких (`v`)."""
    y: Count
    v: Count


# ── reserve.setup: раздел без пары ───────────────────────────────────────────
@dataclass(frozen=True)
class SetupGateway:
    slot: SlotId
    votes: bool                            # шлюз голосует (агент шлюза на связи и знает кворум)


@dataclass(frozen=True)
class Setup:
    """Сервер без пары: собственный адрес для пользователей (и адрес ли это, а не имя), порт AWG, шлюзы, готовность,
    идёт ли приглашение или подключение к чужому. Имена и версии шлюзов бот берёт у `slots`."""
    host: Host
    host_is_ip: bool
    port: Port
    gateways: tuple[SetupGateway, ...]
    ready: bool
    invite_live: bool
    accepting: bool


# ── reserve.pair: пара и связь ───────────────────────────────────────────────
LinkSeen = Literal["ok", "suspect", "down"]
DirWhy = Literal[
    "version_unread",                      # второй сервер ещё не сказал о себе
    "release",                             # линии совместимости разные: стороне `side` нужен выпуск `need`
    "not_ready",                           # у стороны `side` выключено «Готов быть резервом»
    "zone",                                # гостевой зоне принимающей стороны чего-то не хватает: `zone`
    "no_gateway",                          # у отдающей стороны нет шлюза со своим агентом
    "older_reserve",                       # принимающая сторона младше отдающей: `version`, `other`
    "awg_gen",                             # разные поколения AmneziaWG
    "port_clash",                          # порт AWG `port` занят на обоих серверах
    "pkg_stale",                           # данные для переезда у принимающей стороны устарели
]
ZoneLack = Literal["plan", "dnsmasq", "python", "webhook_port", "memory"]
Whose = Literal["me", "peer"]


@dataclass(frozen=True)
class Direction:
    """Готово ли направление переезда и почему нет; поля причины заполнены только у своей причины."""
    ok: bool
    why: DirWhy | None = None
    side: Whose | None = None
    version: Version = ""
    other: Version = ""
    need: Version = ""                     # выпуск, который нужно поставить (`release`)
    zone: ZoneLack | None = None
    need_mb: Count = 0
    free_mb: Count = 0
    port: Port | None = None


@dataclass(frozen=True)
class ReturnHold:
    """Возврат «сразу» держит интервал между переключениями: до какого момента и какой интервал, мин."""
    until: Moment
    minutes: Count


@dataclass(frozen=True)
class GatewayLink:
    """Свой шлюз и его связь с зоной второго сервера (из снимка шлюза)."""
    slot: SlotId
    votes: bool
    seen: LinkSeen | None                  # `None` — шлюз о линке ещё не сказал
    online: bool
    since: Moment | None


@dataclass(frozen=True)
class Pair:
    """Пара: второй сервер (имя, адрес, бот, выпуск и линия, что он говорит о себе), тумблеры и рычаг, связь,
    направления, шлюзы."""
    peer: PeerName
    peer_host: Host
    peer_bot: Annotated[str, Max(64)]      # имя бота второго сервера; пусто — не назвал
    peer_version: Version
    peer_line: Version
    peer_ready: bool
    same_base: bool                        # база второго сервера — копия этой
    ready: bool
    rf_mine: bool                          # «Шлюзы для резерва»
    return_immediate: bool
    healthy_seconds: Count
    return_hold: ReturnHold | None
    has_gateway: bool
    online: bool
    seen: LinkSeen
    down_since: Moment | None
    suspect_floor: Count | None            # тишина линка ниже планки: применён этот порог, с; `None` — в порядке
    out: Direction
    inn: Direction
    gateways: tuple[GatewayLink, ...]


# ── reserve.backing: как этот сервер страхует сервер второго администратора ──
@dataclass(frozen=True)
class GuestGateway:
    slot: int                              # слот у второго сервера
    name: Annotated[str, Max(64)]          # имя шлюза, как его назвал второй сервер
    voter: bool
    down_since: Moment | None
    unseen_since: Moment | None            # с какого момента шлюз не видит свой сервер


InState = Literal["idle", "taking", "serving", "releasing", "relaying"]
MoveKind = Literal["button", "dead", "rf", "code"]


@dataclass(frozen=True)
class Backing:
    """Роль администратора второго сервера: готовность принять его пользователей, связь, шлюзы, приём — без данных о
    пользователях этого сервера."""
    peer: PeerName
    me: PeerName
    version: Version
    inn: Direction
    ready: bool
    awg_ok: bool
    online: bool
    seen: LinkSeen
    down_since: Moment | None
    has_gateway: bool
    rf_via_mine: bool
    rf_peer_since: Moment | None
    free_mb: Count | None
    gateways: tuple[GuestGateway, ...]
    zone_links: tuple[int, ...]
    votes: Seen | None
    my_view: Literal["see", "sus", "uns", "new", "held"] | None
    my_since: Moment | None
    state: InState
    kind: MoveKind | None
    since: Moment | None
    pkg_at: Moment | None
    month: Annotated[str, Max(7)]          # «ГГГГ-ММ»
    in_up: Bytes
    in_down: Bytes
    has_profile: bool                      # у администратора второго сервера есть профиль на этом сервере


__all__ = ["Backing", "DirWhy", "Direction", "GatewayLink", "GuestGateway", "InState", "LinkSeen", "MoveKind", "Pair",
           "ReturnHold", "Seen", "Setup", "SetupGateway", "Whose", "ZoneLack"]

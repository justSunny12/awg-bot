"""snapshot.py — снимок состояния шлюза (слова `snap` и `delta`): закрытый перечень полей, потолки длин,
перечни значений.

Снимок отвечает на четыре вопроса сервера: что на шлюзе стоит из выданного (отпечатки документа, обвязка,
контракт линка), каков шлюз (версия, поколение AWG, адаптеры), что с его сетью (подсети соседей, выход наружу,
адрес в локальной сети, адрес, по которому он достучался до сервера) и сколько уведомлений ждёт в очереди
шлюза с ботом, администратор которого ещё не открыл диалог с ботом (`attn`; шлюз без бота очереди «ждут
прочтения» не держит и поля не шлёт). Вердиктов проверок шлюза в снимке нет: они остаются в его чате. `sanitize` — только
форма: решений стороны в ней нет. Дельта: значение `null` — «поле исчезло»; `rev` растёт на единицу.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Max, Min

BUNDLE_FIELDS: Final = ("admin_ips", "lan_subnets", "lan_mode", "resolver", "peer_lan_nets")   # = link.snap_field(BUNDLE_KEYS)
FACT_FIELDS: Final = ("bundle", "link_contract", "mark_status", "agent_version", "awg_generation", "adapters", "cfg")
FIELDS: Final = FACT_FIELDS + ("peer_nets", "egress_ok", "lan_addr", "rev", "ts", "boot_id", "rsv", "quo", "attn",
                               "srv_ep")
CFG_PRINTS: Final = ("env", "link", "uplink", "mail", "bot", "admin", "server", "reserve", "quorum")   # + "gen"
ATTN_MAX: Final = 999
STR_MAX: Final = 512
LIST_MAX: Final = 64
RSV_SEEN: Final = ("ok", "suspect", "down", "absent")
# слова взгляда кворума `quo.w` — перечень `agent/wire/quorum` (импорт wire → wire), здесь не повторяется


@dataclass(frozen=True)
class Adapter:
    """Адаптер стороны на проводе: поставщик, короткое имя (идёт в ссылку), подпись."""
    p: Literal["telegram"]
    handle: Annotated[str, Max(32)]
    name: Annotated[str, Max(64)]


@dataclass(frozen=True)
class CfgPrints:
    """Поле `cfg`: поколение последнего применённого документа и отпечатки разделов по стоящему (пусто —
    заглушка; раздела, которого шлюз не назвал, — нет ключа)."""
    gen: Annotated[int, Min(0)]
    prints: Mapping[str, Print]


@dataclass(frozen=True)
class PeerNetsSeen:
    """Подсети соседей на шлюзе: все ли встали и каких нет."""
    ok: bool
    missing: tuple[Annotated[str, Max(64)], ...]


@dataclass(frozen=True)
class RsvSnap:
    """Резерв глазами шлюза: связь с резервом, с какого момента, доля, открыта ли пересылка, состояние,
    чей шлюз основы."""
    seen: Literal["ok", "suspect", "down", "absent", ""]
    since: Annotated[str, Max(40)]
    gen: int
    open: bool
    state: Annotated[str, Max(16)]
    primary: Annotated[str, Max(16)]


@dataclass(frozen=True)
class QuoSnap:
    """Кворум глазами шлюза: слово взгляда (`agent/wire/quorum`), с какого момента, поколение состава, эпоха,
    поколение ключа, отпечаток многочлена и отданной точки (пусто — нет)."""
    w: Annotated[str, Max(8)]
    since: Annotated[str, Max(40)]
    g: int
    e: int
    q: int
    qf: Annotated[str, Max(16)] = ""
    pg: Annotated[str, Max(16)] = ""


@dataclass(frozen=True)
class Snapshot:
    """Снимок после `sanitize`; `None` у поля — шлюз его не назвал («не знаю»)."""
    bundle: Mapping[str, Annotated[str, Max(512)]] | None    # ключи BUNDLE_FIELDS
    link_contract: str | None
    mark_status: str | None
    agent_version: str | None
    awg_generation: int | None
    adapters: tuple[Adapter, ...] | None         # None — поля не было; () — бота нет
    cfg: CfgPrints | None
    peer_nets: PeerNetsSeen | None
    egress_ok: bool | None
    lan_addr: str | None                         # IPv4 или пусто
    boot_id: str | None
    ts: str | None
    rev: int | None
    rsv: RsvSnap | None
    quo: QuoSnap | None
    attn: Annotated[int, Min(0), Max(ATTN_MAX)] | None   # только у шлюза с ботом до /start администратора
    srv_ep: str | None                           # IPv4 без порта, одноадресный: где шлюз достучался до сервера (при свежем рукопожатии)


def sanitize(raw: Json) -> dict[str, Json]:
    """Принятое тело (`snap` или поля `delta`) → только поля `FIELDS`, строки с потолками, перечни значений;
    `srv_ep` — только одноадресный IPv4 (иное — поле отброшено, как без него); `null` — «поле исчезло»."""
    ...


def of(stored: Mapping[str, Json]) -> Snapshot:
    """Хранимое (после `sanitize`) → тип."""
    ...


def pack(snap: Mapping[str, Json]) -> dict[str, Json]:
    """Сторона шлюза: только поля `FIELDS`."""
    ...

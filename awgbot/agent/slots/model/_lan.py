"""_lan.py — типы договора slots: локальные сети за шлюзами, адреса в туннеле, связь подсетей, службы, свои
списки, копия настроек шлюза (часть `slots.model`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.agent.slots.model._base import Delivery, PeerNetsSeen, SlotId
from awgbot.agent.wire.gwchan.ownlists import Domain, RejectWhy
from awgbot.proto.types import Addr4, Max, Min, Moment, Net4, SysText


@dataclass(frozen=True)
class Twin:
    """Подсеть за шлюзом и её адрес в туннеле."""
    real: Net4
    twin: Net4


LanIssueKind = Literal["reserved", "wide", "overlap"]


@dataclass(frozen=True)
class LanIssue:
    """Подсеть слота вне адресов в туннеле: внутри служебного пространства, шире /16, пересечение адресов в
    туннеле с `other`; `blocks_link` — из-за неё не собирается конфиг линка."""
    kind: LanIssueKind
    net: Net4
    twin: Net4 | None
    other: Net4 | None
    other_twin: Net4 | None
    blocks_link: bool


# форма / подсеть пользователей / линки / служебные адреса / метка маршрутизации задевает биты меток слотов
SpaceProblem = Literal["format", "users", "links", "service", "mark"]


@dataclass(frozen=True)
class Space:
    """Адреса в туннеле глазами слота: почему выключены целиком (`None` — работают), отказ установки таблицы
    (текст системы; пусто — стоит), подсети слота вне таблицы. Стоит ли таблица в ядре, не узнать (отказ
    `route.lanmap_present`) — не «стоит»: образ ставится заново."""
    problem: SpaceProblem | None
    table_error: SysText
    issues: list[LanIssue]


@dataclass(frozen=True)
class Lan:
    """Локальные сети слота: подсети, их адреса в туннеле, адрес шлюза в его сети, пространство, резолвер, который
    получит шлюз с VPN-транзитом (`None` — своего нет: шлюз возьмёт запасной через аплинк), подсети соседей в
    туннеле и соседи с VPN-транзитом, доставка фидов и что шлюз сказал о подсетях соседей."""
    slot: SlotId
    nets: list[Net4]
    twins: list[Twin]
    addr: Addr4 | None
    space: Space
    resolver: Addr4 | None
    peer_nets: list[Net4]
    peer_links: list[SlotId]
    lists: Delivery
    peer_ack: PeerNetsSeen | None


PeersOff = Literal["", "off", "transit", "few", "line"]


@dataclass(frozen=True)
class Peer:
    """Сосед по связи подсетей: адреса в туннеле его подсетей (его префикс /16 целиком — `Lan.peer_nets`)."""
    slot: SlotId
    twins: list[Net4]


@dataclass(frozen=True)
class Peers:
    """Связь подсетей слота: соседи и почему её нет (`off` — адреса в туннеле выключены, `transit` — у слота
    выключен VPN-транзит, `few` — пригодных слотов с транзитом меньше двух, `line` — шлюз слота на другой линии
    выпусков). Слот чужой линии соседом не бывает."""
    off: PeersOff
    peers: list[Peer]


@dataclass(frozen=True)
class PeerNets:
    """Связь подсетей всех слотов: `off` — адреса в туннеле выключены, `few` — пригодных слотов с транзитом меньше
    двух, `ok` — пригодные слоты с транзитом и их адреса в туннеле (слот чужой линии не берётся)."""
    state: Literal["off", "few", "ok"]
    slots: list[Peer]


@dataclass(frozen=True)
class LanRefused:
    """Подсеть, которую правка не взяла: как её прислали и почему. `other` — у `reserved` пространство, у `twin`
    подсеть списка, с чьим адресом в туннеле пересеклась бы (`twin`, `other_twin` — оба адреса); у прочих причин
    (и у `overlap`) — пусто."""
    entry: Annotated[str, Max(64)]
    why: Literal["many", "format", "ipv6", "public", "wide", "host", "reserved", "overlap", "twin", "users", "link"]
    other: Net4 | None = None
    twin: Net4 | None = None
    other_twin: Net4 | None = None


@dataclass(frozen=True)
class LanPut:
    """Итог правки локальных подсетей: весь список слота после правки, что не взято, адреса в туннеле."""
    kept: list[Net4]
    refused: list[LanRefused]
    twins: list[Twin]


@dataclass(frozen=True)
class Smb:
    """Службы слота: свои, розданные ему от соседей, что с розданным на шлюзе, видны ли свои устройствам
    администратора («SMB в туннеле» включён и записи этого слота стоят)."""
    slot: SlotId
    own: Annotated[int, Min(0)]
    peer: Annotated[int, Min(0)]
    delivery: Delivery
    tunnel: bool


SmbBlock = Literal["", "resolver", "admin_dns", "filter"]


@dataclass(frozen=True)
class SmbTunnel:
    """«SMB в туннеле»: тумблер, что мешает его включить (пусто — ничего), стоят ли записи."""
    on: bool
    blocked: SmbBlock
    applied: bool


@dataclass(frozen=True)
class OwnRejected:
    domain: Domain
    why: RejectWhy


@dataclass(frozen=True)
class OwnLists:
    """Свои списки (одни на все шлюзы) глазами слота: доменов «в туннель» и «напрямую», доставка канона этому
    шлюзу, что из его последних правок сервер не взял."""
    slot: SlotId
    vpn: Annotated[int, Min(0)]
    ru: Annotated[int, Min(0)]
    delivery: Delivery
    rejected: list[OwnRejected]


@dataclass(frozen=True)
class Keep:
    """Копия настроек шлюза в базе сервера: `none` — нет; `saved` — сохранена (`at`); `asked` — шлюзу отправлен
    вопрос о возврате (`asked`: другое устройство в слоте / после восстановления сервера; пусто — та же машина,
    поставленная не с чистого листа: вопрос без вида)."""
    slot: SlotId
    state: Literal["none", "saved", "asked"]
    at: Moment | None
    asked: Literal["", "device", "restore"]

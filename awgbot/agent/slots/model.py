"""model.py — типы договора модуля slots (роль сервера).

Слот — место шлюза на сервере: устройство администратора на машине-шлюзе, её
линк к серверу и канал конфигурации по этому линку. Какой слот несёт трафик
доступа через шлюзы, решает модуль маршрутизации: строка слота этого не знает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Net4, Port

SlotId = Annotated[int, Min(1), Max(64)]
Label = Annotated[str, Max(32)]
JoinId = Annotated[str, Min(16), Max(16)]                # номер заявки сопряжения: 8 случайных байт, hex
Section = Annotated[str, Min(1), Max(32)]                # раздел документа конфигурации
BotToken = Annotated[str, Min(20), Max(128)]


@dataclass(frozen=True)
class Slot:
    """`preferred` — берёт трафик при холодном старте (не больше одного слота);
    `lan_subnets` — локальные подсети за шлюзом; `lan_mode` — «за шлюзом — без
    VPN»; `online` — канал конфигурации на связи; `link_ok` — линк отвечает
    (`None` — ещё не мерили); `handshake_age` — секунд с последнего рукопожатия
    линка (`None` — не было); `join` — идёт сопряжение или замена устройства."""
    id: SlotId
    device: DeviceId
    link_if: IfName
    link_port: Port
    link_cidr: Net4
    preferred: bool
    label: Label
    lan_subnets: list[Net4]
    lan_mode: bool
    created_at: Moment
    online: bool
    link_ok: bool | None
    handshake_age: Annotated[int, Min(0)] | None
    join: "Join | None"


Slots = list[Slot]

JoinKind = Literal["new", "replace", "same"]             # новый слот / другое устройство в слоте / то же заново
JoinStage = Literal["issued", "connected", "accepted", "closing"]


@dataclass(frozen=True)
class Join:
    """Сопряжение слота: заявка выдана, шлюз подключился (можно вводить код),
    код принят, заявка закрывается."""
    id: JoinId
    kind: JoinKind
    stage: JoinStage
    expires_at: Moment
    left: Annotated[int, Min(0), Max(3)]                 # попыток кода осталось


@dataclass(frozen=True)
class Adapter:
    """Адаптер шлюза — через что он говорит с администратором: `p` — протокол
    («telegram»), `handle` — имя для ссылки, `name` — подпись."""
    p: Annotated[str, Min(1), Max(16)]
    handle: Annotated[str, Max(64)]
    name: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Failed:
    section: Section
    why: Annotated[str, Max(200)]


@dataclass(frozen=True)
class CfgAck:
    """Ответ шлюза на документ конфигурации: `gen` и `digest` — на какой
    документ; `applied` — применено; `wait` — ждёт ответа человека на шлюзе;
    `declined` — человек отклонил; `failed` — не применилось и почему; `retry`
    — отказ временный, шлюз попробует сам."""
    gen: Annotated[int, Min(0)]
    digest: Annotated[str, Max(64)]
    applied: list[Section]
    wait: list[Section]
    declined: list[Section]
    failed: list[Failed]
    retry: bool


@dataclass(frozen=True)
class ChannelState:
    """Канал конфигурации слота. `since` — с какого момента на связи (`None` —
    не на связи); `agent` — версия шлюза, `caps` — его возможности (без сессии
    — из последнего приветствия); `snapshot_age` — секунд с последнего снимка
    шлюза по часам сервера (`None` — снимка не было); `adapters` — через что
    шлюз говорит с администратором (пусто — шлюз без бота); `ack` — ответ на
    последний документ (`None` — ответа не было); `error` — последняя причина
    отказа сессии и когда (`None` — отказов не было)."""
    since: Moment | None
    agent: Annotated[str, Max(24)]
    proto: Annotated[int, Min(0)]
    caps: list[Annotated[str, Max(16)]]
    snapshot_age: Annotated[int, Min(0)] | None
    adapters: list[Adapter]
    ack: CfgAck | None
    error: Annotated[str, Max(240)] | None


LanEntries = Annotated[list[Annotated[str, Min(1), Max(64)]], Max(64)]   # подсети, как их ввёл человек

LanWhy = Literal[
    "format",                # не IPv4-подсеть
    "public",                # не частная
    "size",                  # длина префикса вне /16…/30
    "reserved",              # внутри служебного пространства адресов в туннеле
    "overlap",               # пересекается с другой подсетью списка — сама или адресами в туннеле
    "users",                 # подсеть пользователей
    "link",                  # подсеть линка
]


@dataclass(frozen=True)
class LanRefused:
    entry: Annotated[str, Max(64)]
    why: LanWhy
    other: Annotated[str, Max(64)] = ""                  # с чем пересеклась


@dataclass(frozen=True)
class LanPut:
    """Итог правки локальных подсетей: `kept` — что записано (весь список
    слота после правки); `refused` — что не взято и почему; `resolver` — адрес
    резолвера, который получит шлюз (`None` — возьмёт запасной через аплинк)."""
    kept: list[Net4]
    refused: list[LanRefused]
    resolver: Addr4 | None


RekeyStage = Literal[
    "",                      # смены нет
    "staged",                # новые ключи выпущены, шлюзу ещё не предложены (не на связи)
    "asked",                 # шлюз спросил человека
    "going",                 # согласие получено, сервер переключается
    "declined",              # шлюз отказал — строка карточки на сутки
]


@dataclass(frozen=True)
class Rekey:
    stage: RekeyStage
    since: Moment | None


@dataclass(frozen=True)
class BotChoice:
    """Бот шлюза при сопряжении: токен или «без бота» (`token` — `None`):
    шлюз без бота пишет администратору письмом, вопросы решаются с терминала."""
    token: BotToken | None


@dataclass(frozen=True)
class JoinCommand:
    """Команда для машины-шлюза. `kit` — выпуска на GitHub для этой версии нет
    (сервер на своей сборке): шлюз ставится только из набора."""
    slot: SlotId
    join: JoinId
    command: Annotated[str, Max(4096)]
    expires_at: Moment
    kit: bool


JoinResult = Literal[
    "ok",                    # код верный: слот записан
    "format",                # не похоже на код — попытка не тратится
    "wait",                  # шлюз ещё не подключился
    "wrong",                 # код не тот — попытка потрачена
    "refused",               # попытки кончились: заявка закрыта
    "gone",                  # заявки нет
    "expired",               # срок заявки вышел
]


@dataclass(frozen=True)
class JoinVerdict:
    result: JoinResult
    left: Annotated[int, Min(0), Max(3)]


# ── виды для экранов слотов ──────────────────────────────────────────────────
# Карточку слота собирают записи многих частей модуля (линк, канал, документ, копия
# настроек шлюза, адреса в туннеле); поля видов — те, что показывают экраны, под теми же
# именами. Моменты прежних записей — строкой как есть: экран разбирает их сам, а пустое
# значение значит «не было».
When = Annotated[str, Max(40)]
Line = Annotated[str, Max(2048)]                         # строка со шлюза или прежней записи — экран экранирует сам
Name = Annotated[str, Max(256)]                          # имя устройства или «имя (подпись)» слота


@dataclass(frozen=True)
class Named:
    """Слот и его имя для кнопок и строк: «имя (подпись)» или имя устройства."""
    slot: SlotId
    name: Name


NamedSlots = list[Named]


@dataclass(frozen=True)
class BotIdentity:
    """Бот шлюза для ссылки в чат с ним: из ответа по его токену или из снимка канала."""
    username: Annotated[str, Max(64)]
    name: Name


@dataclass(frozen=True)
class OldUplink:
    """Шлюз, ещё не поднимавший аплинк нового интерфейса (переезд профилей): после
    финала он потеряет связь. `no_bot` — своего бота нет: аплинк подтверждают на шлюзе."""
    slot: SlotId
    name: Name
    bot: BotIdentity | None
    no_bot: bool


OldUplinks = list[OldUplink]
SmbBlock = Literal["", "resolver", "admin_dns", "filter"]


@dataclass(frozen=True)
class SmbTunnel:
    """«SMB в туннеле»: тумблер и что мешает его включить (пусто — ничего)."""
    on: bool
    blocked: SmbBlock


@dataclass(frozen=True)
class SlotDevice:
    """Устройство слота: имя и расход месяца со стороны сервера."""
    id: DeviceId
    name: Name
    rx_month: Annotated[int, Min(0)]
    tx_month: Annotated[int, Min(0)]


@dataclass(frozen=True)
class RekeyCard:
    """Смена ключей линка для карточки: стадия записи перехода (`staged`, `asked`,
    `switched`, `declined`; пусто — смены нет), без вопроса ли она (`auto`: `i1`, `join`) и
    отпечаток новой пары."""
    state: Annotated[str, Max(16)]
    auto: Annotated[str, Max(16)]
    fp: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Ping:
    """Последний удачный замер пинга с сервера до шлюза (не старше суток)."""
    ms: Annotated[int, Min(0)]
    at: When


@dataclass(frozen=True)
class JoinCard:
    """Сопряжение слота для строки карточки и списка: ждёт шлюз, ждёт код, ждёт новое устройство."""
    state: Literal["waiting", "code", "replace"]
    until: When


@dataclass(frozen=True)
class Row:
    """Слот строкой экранов: слот, его устройство, несёт ли трафик и как давно не отвечает,
    имя с подписью, смена ключей, пинг из памяти, сопряжение. `down_since` — unix-момент
    падения (0 — не известен), `down_ticks` и `up_ticks` — такты окна проверки."""
    gateway: Slot
    device: SlotDevice | None
    active: bool
    unavailable: bool
    down_ticks: Annotated[int, Min(0)]
    up_ticks: Annotated[int, Min(0)]
    down_since: Annotated[int, Min(0)]
    display: Name
    rekey: RekeyCard
    ping: Ping | None
    join_card: JoinCard | None


@dataclass(frozen=True)
class CfgFailed:
    section: Annotated[str, Max(64)]
    why: Line


@dataclass(frozen=True)
class CfgCard:
    """Документ конфигурации слота глазами карточки: поколение на шлюзе, что расходится,
    что отказано, что ждёт человека, что отклонено, когда применён, почему не собран."""
    gen: Annotated[int, Min(0)]
    due: list[Annotated[str, Max(64)]]
    failed: list[CfgFailed]
    wait: list[Annotated[str, Max(64)]]
    declined: list[Annotated[str, Max(64)]]
    applied_at: When
    env_err: Line
    link_err: Line
    uplink_err: Line
    uplink_fp: Annotated[str, Max(64)]


@dataclass(frozen=True)
class ListsAck:
    """Ответ шлюза на последнюю доставку списков доменов."""
    ok: bool
    error: Line


@dataclass(frozen=True)
class PeerNetsAck:
    """Подсети соседей на шлюзе по его снимку: все ли встали и каких нет."""
    ok: bool
    missing: list[Line]


@dataclass(frozen=True)
class ChannelCard:
    """Канал конфигурации глазами карточки: на связи (сессия и свежий хендшейк), был ли
    хоть раз, жив ли линк, когда видели, возраст снимка, версия и поколение AWG шлюза и
    своё, взгляд шлюза на выход наружу, устарел ли агент, расхождение часов, ответ на
    списки, причина последнего обрыва, подсети соседей и адрес шлюза в локальной сети."""
    online: bool
    ever: bool
    link_fresh: bool
    seen: When
    age: Annotated[int, Min(0)] | None
    agent: Line
    awg_gen: int | None
    awg_gen_mine: int | None
    has_snap: bool
    egress_gw: bool | None
    outdated: bool
    clock_skew: int | None
    lists: ListsAck | None
    error: Line
    peer_nets: PeerNetsAck | None
    lan_addr: Line
    cfg: CfgCard


@dataclass(frozen=True)
class SmbCard:
    """SMB слота числами: свои, раздано соседями, что с ними на шлюзе, видны ли свои
    устройствам администратора («SMB в туннеле»)."""
    own: Annotated[int, Min(0)]
    peer: Annotated[int, Min(0)]
    state: Annotated[str, Max(16)]
    error: Line
    tunnel: bool


@dataclass(frozen=True)
class OwnCard:
    """Свои списки слота числами и что с ними на шлюзе."""
    vpn: Annotated[int, Min(0)]
    ru: Annotated[int, Min(0)]
    state: Annotated[str, Max(16)]
    error: Line


@dataclass(frozen=True)
class KeepCard:
    """Копия настроек шлюза в резервной копии сервера: сохранена, ждёт решения (и какого),
    агент её не присылает."""
    state: Annotated[str, Max(16)]
    at: When
    asked: Annotated[str, Max(16)]


@dataclass(frozen=True)
class LanIssue:
    """Подсеть слота вне адресов в туннеле: в служебном пространстве, шире /16 или в
    пересечении с другой; `blocks_link` — из-за неё не соберётся конфиг линка."""
    kind: Annotated[str, Max(16)]
    net: Annotated[str, Max(64)]
    twin: Annotated[str, Max(64)]
    other: Annotated[str, Max(64)]
    other_twin: Annotated[str, Max(64)]
    blocks_link: bool


@dataclass(frozen=True)
class LanSpace:
    """Адреса в туннеле для карточки: почему выключены целиком (`problem`, ключ настройки
    для починки — `key`), отказ установки таблицы, подсети слота вне таблицы."""
    problem: Line
    key: Annotated[str, Max(64)]
    error: Line
    issues: list[LanIssue]


@dataclass(frozen=True)
class Twin:
    """Подсеть за шлюзом и её адрес в туннеле."""
    real: Annotated[str, Max(64)]
    twin: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Card:
    """Карточка слота: строки всех слотов (соседние строки и кнопки), к строке этого — внешний
    адрес, связь подсетей (подсети соседей и соседи с VPN-транзитом), адреса в туннеле, канал,
    бот шлюза, SMB, свои списки, строка I1 линка, копия настроек, есть ли у шлюза свой бот,
    сколько уведомлений ждёт прочтения на шлюзе (`None` — не известно) и отказал ли недавно
    пинг (тогда замер при открытии не повторяется)."""
    slot: SlotId
    rows: list[Row]
    ext_ip: Annotated[str, Max(64)] | None
    peer_nets: list[Annotated[str, Max(64)]]
    peer_links: list[Named]
    lan_space: LanSpace
    lan_twins: list[Twin]
    channel: ChannelCard | None
    agent_bot: BotIdentity | None
    smb: SmbCard | None
    own_lists: OwnCard | None
    i1: Line
    keep: KeepCard | None
    no_bot: bool
    attn: Annotated[int, Min(1)] | None
    ping_failed: bool


@dataclass(frozen=True)
class PeerCard:
    """Сосед слота по связи подсетей: слот, имя, подпись, адреса в туннеле его сети."""
    slot: SlotId
    name: Name
    label: Label
    twins: list[Annotated[str, Max(64)]]


PeersOff = Literal["", "off", "transit", "few"]


@dataclass(frozen=True)
class Peers:
    """Связь подсетей слота: соседи и почему её нет (`off` — адреса в туннеле выключены,
    `transit` — у слота выключен VPN-транзит, `few` — слотов с транзитом меньше двух)."""
    off: PeersOff
    cards: list[PeerCard]


@dataclass(frozen=True)
class PeerPair:
    """Слот с VPN-транзитом строкой связи подсетей: имя, подпись, адреса в туннеле."""
    name: Name
    label: Label
    nets: list[Annotated[str, Max(64)]]


@dataclass(frozen=True)
class PeerNets:
    """Связь подсетей всех слотов: `off` — адреса в туннеле выключены, `few` — слотов с
    VPN-транзитом меньше двух, `ok` — слоты с транзитом."""
    state: Literal["off", "few", "ok"]
    pairs: list[PeerPair]


@dataclass(frozen=True)
class Drift:
    """Расхождение конфигурации слота целиком: имя с подписью, строки, число расхождений."""
    name: Name
    lines: list[Annotated[str, Max(4096)]]
    n: Annotated[int, Min(0)]


# причины отказов `failed{why}`
NO_SLOT: Final = "no_slot"                             # такого слота нет
NO_ADMIN: Final = "no_admin"                             # профиля администратора ещё нет
LIMIT: Final = "limit"                                   # слотов больше не завести (потолок или настройки не знают порта и подсети)
DEVICE: Final = "device"                                 # устройство не годится слоту (`data.device`: foreign, busy, twin, no_key)
FLEET: Final = "fleet"                                   # идёт набор обновлений: устройство слота сейчас не меняется
LINK: Final = "link"                                     # скрипт линка отказал (`data.detail` — его ответ)
BUSY: Final = "busy"                                     # идёт переключение трафика — повторить через несколько секунд
REKEY_ACTIVE: Final = "rekey_active"                     # смена ключей линка уже идёт
OLD_AGENT: Final = "old_agent"                           # шлюз этого не умеет (нет возможности канала)
LAN_NEEDED: Final = "lan_needed"                         # «за шлюзом — без VPN» требует локальной подсети
JOINED: Final = "joined"                                 # код уже принят: сопряжение не отменить
JOINING: Final = "joining"                               # идёт подключение шлюза командой (до часа) — дождаться итога или отменить его
BOT: Final = "bot"                                       # токен не годится слоту (`data.bot`: server, taken, refused)
SMB: Final = "smb"                                       # «SMB в туннеле» не включить (`data.smb`: resolver, admin_dns, filter)
                                                         # или тумблер не записан в настройки (без `data.smb`, слова — `data.detail`)
GUEST: Final = "guest"                                   # гостевой экземпляр: слотами на хосте сервера не управляет

"""model.py — типы договора модуля firewall: таблица файервола хоста `inet awg_bot_guard` и фильтр входа.

Спецификация таблицы — один вид (`core.fw.model.HostSpec`), собирает её только этот модуль: из своих настроек,
операций нижних модулей (`peers`, `resolver`, `devices`, `slots`) и ответов верхних (порт `Sections` — резерв, порт
`Sshd` — `sshaccess`).

Вход по SSH из туннеля — постоянное правило таблицы, при любом положении фильтра: из подсетей пользователей к порту
sshd пускаются только адреса устройств администратора (`admins`) и записи списка входа, лежащие внутри подсетей
пользователей (`Resolved.tunnel4`); всё прочее из туннеля к этому порту — отказ до рукопожатия TCP. Фильтр входа
(включённый) закрывает вход снаружи всем, кроме списка; список это множество только расширяет. Порты правила — порт
таблицы (`app.network.ssh_port`) и все порты, которые слушает sshd. sshd — у `sshaccess`; блокировки адресов — у `blocks`; учёт РФ-трафика — у `traffic`; таблицы шлюза — у
сторон `gw.*`, которые исполняют половину договора «вход» (`Inbound`, `api.py`) по-своему (различия названы там). На шлюзе правило то же: из туннеля к sshd — устройства администратора и
туннельные записи своего списка (`Resolved.tunnel4` — внутри подсетей туннеля шлюза); фильтр снаружи — IPv4 и IPv6.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Net4, Port, Seconds

TRY_MIN: Final = 30                                      # срок пробы, с — пределы службы хоста (сверяет тест договора)
TRY_MAX: Final = 900
TRIAL_DEFAULT: Final = 180

Entry = Annotated[str, Min(1), Max(253)]                 # адрес, сеть или имя хоста
Entries = Annotated[list[Entry], Max(64)]
NetAny = Annotated[str, Max(49)]                         # сеть или адрес IPv4/IPv6 записью CIDR
OsUser = Annotated[str, Max(32)]                         # кто под sudo в терминале
TrialSeconds = Annotated[int, Min(TRY_MIN), Max(TRY_MAX)]
TrialId = Annotated[int, Min(1)]
TableText = Annotated[str, Max(262_144)]                 # текст таблицы nft, как его поставит служба хоста

Channel = Literal["terminal", "chat"]                    # откуда действие: по актору вызова
Outcome = Literal["confirmed", "rolled", "expired", "cut"]
TrialKind = Literal["on", "list"]                        # проба включает фильтр / меняет список при включённом
Synced = Literal["ok", "applied", "nat"]                 # таблица совпала / переставлена / стоит только NAT
EntryShape = Literal["empty", "chars", "net", "host", "ipv6"]   # чем запись не адрес, не сеть и не имя


@dataclass(frozen=True)
class By:
    channel: Channel
    user: OsUser


@dataclass(frozen=True)
class Filter:
    """Настройки фильтра входа."""
    enabled: bool
    allow: list[Entry]
    ssh_port: Port
    open_tcp: list[Port]
    open_udp: list[Port]


@dataclass(frozen=True)
class Resolved:
    """Что из списка входа встаёт адресами: `allow4`, `allow6` — все адреса списка (вход снаружи при включённом
    фильтре); `tunnel4` — те из `allow4`, что лежат целиком внутри подсетей пользователей (сеть, лишь содержащая
    подсеть пользователей, туда не входит): им открыт вход из туннеля при любом положении фильтра; `unresolved` —
    имена, которые не разрешаются; `held` — из них стоят прежними адресами (из принятой таблицы); `open_to_all` —
    фильтр включён, а адресов нет: вход снаружи открыт всем (вход из туннеля — по постоянному правилу и тогда)."""
    allow4: list[NetAny]
    allow6: list[NetAny]
    tunnel4: list[NetAny]
    unresolved: list[Entry]
    held: list[Entry]
    open_to_all: bool


@dataclass(frozen=True)
class HostTable:
    """Таблица на хосте: стоит ли, совпадает ли принятая с тем, что должно стоять, и файл загрузки с принятой, держит
    ли NAT; `trial_left` — секунд до конца пробы (0 — пробы нет); `try_over` — проба кончилась, а принятая в ядро ещё
    не вернулась; `admins` — устройства администратора, которым открыт вход из туннеля (правило стоит при любом
    положении фильтра); `admins_live` — они же в ядре (`None` — таблицы или набора нет); `tunnel4` — адреса списка
    из туннеля, которым открыт тот же вход; `tunnel_ports` — порты постоянного правила (порт таблицы и порты sshd)."""
    present: bool
    current: bool
    in_file: bool
    nat: bool
    trial_left: Seconds
    try_over: bool
    admins: list[Addr4]
    admins_live: list[Addr4] | None
    tunnel4: list[NetAny]
    tunnel_ports: list[Port]
    tunnel_nets4: list[Net4]
    udp_ports: list[Port]


@dataclass(frozen=True)
class Rivals:
    """Вторые владельцы правил на хосте; `None` — не узнать."""
    ufw: bool | None
    firewalld: bool | None


@dataclass(frozen=True)
class Plan:
    """Что встанет, если применить: разбор списка и текст таблицы; `tunnel_ports` — порты постоянного правила входа
    из туннеля."""
    filter: bool
    resolved: Resolved
    ssh_port: Port
    admins: list[Addr4]
    tunnel_ports: list[Port]
    tunnel_nets4: list[Net4]
    udp_ports: list[Port]
    table: TableText


@dataclass(frozen=True)
class Trial:
    """Идущая проба. `was` — список до пробы (`None` — фильтра не было)."""
    id: TrialId
    kind: TrialKind
    allow: list[Entry]
    was: list[Entry] | None
    seconds: TrialSeconds
    until: Moment
    by: By


@dataclass(frozen=True)
class TrialEnd:
    """Кончившаяся проба. `now` — что действует по настройкам на её конец (`None` — фильтр выключен); `ended_by` —
    кто снял её своим действием."""
    id: TrialId
    outcome: Outcome
    kind: TrialKind
    allow: list[Entry]
    was: list[Entry] | None
    now: list[Entry] | None
    by: By
    ended_by: By | None
    until: Moment


@dataclass(frozen=True)
class Off:
    """Фильтр выключен в настройках. `trial` — проба, снятая вместе с ним; `applied` — таблица без фильтра стоит
    (нет — её доставит сверка)."""
    trial: TrialEnd | None
    applied: bool


@dataclass(frozen=True)
class Added:
    """Итог добавления: список после правки (на шлюзе пересекающиеся записи схлопнуты в покрывающую сеть);
    `applied` — таблица стоит по новому списку (нет — её доставит сверка)."""
    entries: list[Entry]
    applied: bool


@dataclass(frozen=True)
class Removed:
    """`trial` — убрано пробой (терминал при включённом фильтре): настройки изменятся при
    подтверждении; на шлюзе проб нет — всегда `None`."""
    allow: list[Entry]
    trial: Trial | None


@dataclass(frozen=True)
class Relay:
    """Пересылка хвоста UDP гостевой зоны (`fw.host_relay`): стоит ли правило и сколько пакетов через него прошло."""
    present: bool
    packets: Annotated[int, Min(0)]


# ── разделы таблицы, которые знают верхние (порт `Sections`, исполняет резерв) ──

@dataclass(frozen=True)
class PairLink:
    """Линк пары серверов: вход — только канал пары с адреса второй стороны."""
    link: IfName
    peer4: Addr4
    port: Port


@dataclass(frozen=True)
class RfPeer:
    """РФ-доступ через второй сервер: `offer4` — даю шлюзы (адрес второй стороны в линке пары); `self4` — беру шлюзы
    второго (свой адрес в линке пары)."""
    offer4: Addr4 | None
    self4: Addr4 | None


@dataclass(frozen=True)
class Responder:
    """Ответчик кворума на втором адресе интерфейса AWG."""
    link: IfName
    net4: Net4
    resp4: Addr4
    port: Port


@dataclass(frozen=True)
class ZoneTg:
    """Выход шлюзов основы из зоны резерва в Telegram."""
    link: IfName
    net4: Net4
    out4: tuple[Net4, ...]


ZonePhase = Literal["taking", "serving", "relay"]


@dataclass(frozen=True)
class Zone:
    """Гостевая зона резерва в своей фазе; поля, которых фаза не несёт, — пусты или `None`."""
    phase: ZonePhase
    udp_ports: tuple[Port, ...]
    veth_if: IfName | None
    zone4: Addr4 | None
    zone_net4: Net4 | None
    pool4: tuple[Net4, ...]
    webhook_port: Port | None
    tg_pool4: tuple[Net4, ...]
    rf_if: IfName | None
    rf_zone4: Addr4 | None
    relay_host4: Addr4 | None
    relay_port: Port | None


@dataclass(frozen=True)
class Extra:
    """Всё, что о таблице знают верхние модули, одним ответом."""
    pair: PairLink | None = None
    rfpeer: RfPeer | None = None
    responder: Responder | None = None
    zone: Zone | None = None
    zone_tg: ZoneTg | None = None
    zone_link_ports: tuple[Port, ...] = ()               # порты сторон линков шлюзов основы у хоста резерва


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`)
# filter_off: фильтр входа выключен — вход снаружи не ограничен (из туннеля — по постоянному правилу);
# open_unresolved: вход снаружи открыт всем, имена списка не разрешаются; open_empty: вход снаружи открыт всем — список пуст; unresolved: имена списка не разрешаются (данные:
# `names`); no_listen_port: в таблице нет порта ни одного интерфейса AWG; rival_ufw, rival_firewalld — второй
# владелец правил
RemarkCode = Literal["filter_off", "open_unresolved", "open_empty", "unresolved", "no_listen_port", "rival_ufw",
                     "rival_firewalld"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_ADDRESS: Final = "no_address"                         # включить нельзя: список пуст
LAST_ADDRESS: Final = "last_address"                     # убрать нельзя: последний адрес при включённом фильтре
ABSENT: Final = "absent"                                 # убирать нечего
ENTRY: Final = "entry"                                   # запись не адрес, не сеть и не имя (`data.entry`, `data.shape`)
TRIAL_RUNNING: Final = "trial_running"
TRIAL_GONE: Final = "trial_gone"                         # пробы с этим номером нет (`data.outcome` — чем кончилась)
NOT_ACCEPTED: Final = "not_accepted"                     # служба хоста таблицу не приняла: проба идёт дальше
                                                         # (`data` — поля отказа службы хоста `op`, `code`, `why`, `detail`)
PORT: Final = "port"                                     # не порт (`data.port`)
# сторона шлюза (`gw.sshaccess`): цепочки входа в обвязке нет; перевыставление обвязки не уложилось в
# срок — файл оставлен, фильтр сменится, когда она доработает (`data.on`)
OLD_PLUMBING: Final = "old_plumbing"
TIMEOUT: Final = "timeout"
# отказ `busy{why}`: идёт применение обвязки шлюза (замок применения агента)
APPLYING: Final = "applying"
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`

# ── настройки ────────────────────────────────────────────────────────────────
# файл — `agent/network.yaml`
_NET: Final = "agent/network.yaml"
ENABLED: Final = Setting("app.firewall.enabled", False, Limits("bool"), _NET)
ALLOW: Final = Setting("app.firewall.ssh_allow", (), Limits("list"), _NET)
OPEN_TCP: Final = Setting("app.firewall.open_tcp", (), Limits("list"), _NET)
OPEN_UDP: Final = Setting("app.firewall.open_udp", (), Limits("list"), _NET)
SSH_PORT: Final = Setting("app.network.ssh_port", 22, Limits("int", 1, 65535), _NET)
SETTINGS: Final = (ENABLED, ALLOW, OPEN_TCP, OPEN_UDP, SSH_PORT)

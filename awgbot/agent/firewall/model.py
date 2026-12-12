"""model.py — типы договора модуля firewall: таблица файервола хоста `inet awg_bot_guard` и фильтр входа.

Спецификация таблицы — один вид (`core.fw.model.HostSpec`), собирает её только этот модуль: из своих настроек,
операций нижних модулей (`peers`, `resolver`, `devices`, `slots`) и ответа верхнего (порт `Sshd` — `sshaccess`).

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
from awgbot.proto.types import Addr4, Max, Min, Net4, Port

Entry = Annotated[str, Min(1), Max(253)]                 # адрес, сеть или имя хоста
Entries = Annotated[list[Entry], Max(64)]
OPEN_PORTS: Final = 64                                   # портов в перечне (`core.fw.model.HOST_PORTS`)
NetAny = Annotated[str, Max(49)]                         # сеть или адрес записью CIDR; в списке входа — только IPv4

Synced = Literal["ok", "applied", "nat"]                 # таблица совпала / переставлена / стоит только NAT
EntryShape = Literal["empty", "chars", "net", "host", "ipv6"]   # чем запись не адрес, не сеть и не имя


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
    """Что из списка входа встаёт адресами: `allow4` — все адреса списка (вход снаружи при включённом фильтре; IPv6
    в список не принимается, ответы AAAA отбрасываются, по IPv6 к SSH не пускается никто); `tunnel4` — те из `allow4`, что лежат целиком внутри подсетей пользователей (сеть, лишь содержащая
    подсеть пользователей, туда не входит): им открыт вход из туннеля при любом положении фильтра; `unresolved` —
    имена, которые не разрешаются; `held` — из них стоят прежними адресами (из принятой таблицы); `open_to_all` —
    фильтр включён, а адресов нет: вход снаружи открыт всем (вход из туннеля — по постоянному правилу и тогда)."""
    allow4: list[NetAny]
    tunnel4: list[NetAny]
    unresolved: list[Entry]
    held: list[Entry]
    open_to_all: bool


@dataclass(frozen=True)
class HostTable:
    """Таблица на хосте: стоит ли, совпадает ли принятая с тем, что должно стоять, и файл загрузки с принятой, держит
    ли NAT; `admins` — устройства администратора, которым открыт вход из туннеля (правило стоит при любом
    положении фильтра); `admins_live` — они же в ядре (`None` — таблицы или набора нет); `tunnel4` — адреса списка
    из туннеля, которым открыт тот же вход; `tunnel_ports` — порты постоянного правила (порт таблицы и порты sshd)."""
    present: bool
    current: bool
    in_file: bool
    nat: bool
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
class Off:
    """Фильтр выключен в настройках. `applied` — таблица без фильтра стоит (нет — её доставит сверка)."""
    applied: bool


@dataclass(frozen=True)
class Added:
    """Итог добавления: список после правки (на шлюзе пересекающиеся записи схлопнуты в покрывающую сеть);
    `applied` — таблица стоит по новому списку (нет — её доставит сверка)."""
    entries: list[Entry]
    applied: bool


@dataclass(frozen=True)
class Removed:
    """Список после правки; `applied` — таблица стоит по новому списку (нет — её доставит сверка; запись из
    настроек уже убрана, повтор ответил бы «такой нет»)."""
    allow: list[Entry]
    applied: bool


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`)
# filter_off: фильтр входа выключен — вход снаружи не ограничен (из туннеля — по постоянному правилу);
# open_unresolved: вход снаружи открыт всем, имена списка не разрешаются; open_empty: вход снаружи открыт всем — список пуст; unresolved: имена списка не разрешаются (данные:
# `names`); no_listen_port: в таблице нет порта ни одного интерфейса AWG; rival_ufw, rival_firewalld — второй
# владелец правил
RemarkCode = Literal["filter_off", "open_unresolved", "open_empty", "unresolved", "no_listen_port", "rival_ufw",
                     "rival_firewalld"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_ADDRESS: Final = "no_address"                         # включить нельзя: список пуст
PORT_DRIFT: Final = "port_drift"                         # включить нельзя: sshd слушает не порт таблицы
                                                         # (`data.table`, `data.listening`) — фильтр запер бы вход
LAST_ADDRESS: Final = "last_address"                     # убрать нельзя: без записи фильтр открыл бы вход всем
                                                         # (имя, не разрешавшееся ни разу, адресом не считается)
ABSENT: Final = "absent"                                 # убирать нечего
ENTRY: Final = "entry"                                   # запись не адрес, не сеть и не имя (`data.entry`, `data.shape`)
PORT: Final = "port"                                     # не порт (`data.port`)
# сторона шлюза (`gw.sshaccess`): таблица обвязки есть, а цепочки входа в ней нет (старого образца); таблицы
# обвязки нет вовсе (обвязку сняли); перевыставление обвязки не уложилось в срок — файл оставлен, фильтр сменится,
# когда она доработает (`data.on`)
OLD_PLUMBING: Final = "old_plumbing"
NO_PLUMBING: Final = "no_plumbing"
TIMEOUT: Final = "timeout"
# отказ `busy{why}`: идёт применение обвязки шлюза (замок применения агента)
APPLYING: Final = "applying"
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`; порт sshd не узнан при
# включении — `unavailable{why: sshd}`; идёт смена порта — `busy{why: job, kind: sshdport}`

# ── настройки ────────────────────────────────────────────────────────────────
# файл — `agent/network.yaml`
_NET: Final = "agent/network.yaml"
ENABLED: Final = Setting("app.firewall.enabled", False, Limits("bool"), _NET, restore="current")
ALLOW: Final = Setting("app.firewall.ssh_allow", (), Limits("list"), _NET, restore="current")
OPEN_TCP: Final = Setting("app.firewall.open_tcp", (), Limits("list"), _NET, restore="current")
OPEN_UDP: Final = Setting("app.firewall.open_udp", (), Limits("list"), _NET, restore="current")
SSH_PORT: Final = Setting("app.network.ssh_port", 22, Limits("int", 1, 65535), _NET, restore="current")
SETTINGS: Final = (ENABLED, ALLOW, OPEN_TCP, OPEN_UDP, SSH_PORT)

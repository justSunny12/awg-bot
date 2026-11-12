"""model.py — типы договора модуля fw."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Addr4, IfName, Max, Min, Net4, Port

HOST_NETS = 4096                         # сетей или адресов в одном наборе таблицы хоста
HOST_IFS = 64                            # интерфейсов в одном перечне
HOST_PORTS = 64                          # портов в одном перечне
HOST_NOTES = 256                         # имён вайтлиста со своими адресами
TRY_MIN = 30                             # с — короче пробу не успеть проверить
TRY_MAX = 900                            # с — дольше проба уже не проба (столько даёт установщик)

NetAny = Annotated[str, Max(49)]         # сеть или адрес (IPv4, для вайтлиста — и IPv6) записью CIDR; форму и вид проверяет core
PortOrNone = Annotated[int, Min(0), Max(65535)]   # порт; 0 — нет
Phase = Literal["", "idle", "taking", "serving", "relay"]   # состояние гостевой зоны резерва
Nets = Annotated[tuple[NetAny, ...], Max(HOST_NETS)]
Addrs = Annotated[tuple[Addr4, ...], Max(HOST_NETS)]
Ifs = Annotated[tuple[IfName, ...], Max(HOST_IFS)]
Ports = Annotated[tuple[Port, ...], Max(HOST_PORTS)]


@dataclass(frozen=True)
class DropImage:
    """Принятый список заблокированных адресов и его поколение (нет принятого — поколение 0, список пуст)."""
    gen: int
    addrs: tuple[Addr4, ...]


@dataclass(frozen=True)
class HostNote:
    """Имя вайтлиста входа снаружи и адреса, в которые оно разрешилось: строкой-
    комментарием в файле таблицы (по ней держатся прежние адреса имени, когда
    оно перестало разрешаться)."""
    name: Annotated[str, Max(253)]
    nets: Annotated[tuple[NetAny, ...], Max(64)]


@dataclass(frozen=True)
class Quarantine:
    """Линк сопряжения до верного кода: канал — только своей паре адресов."""
    link: IfName
    vps: Addr4
    gw: Addr4


@dataclass(frozen=True)
class HostSpec:
    """Таблица файервола хоста `inet awg_bot_guard` — что в ней должно стоять.
    Только сетевые понятия: порты, адреса, подсети, интерфейсы. Кто эти адреса
    и почему — знает тот, кто спецификацию собрал."""
    ssh_port: Port
    ssh_allow4: Nets = ()                              # вайтлист входа снаружи, IPv4
    ssh_allow6: Nets = ()                              # и IPv6
    ssh_open: bool = False                             # вайтлист пуст — вход открыт всем
    ssh_notes: Annotated[tuple[HostNote, ...], Max(HOST_NOTES)] = ()
    tunnel_nets4: Nets = ()                            # подсети туннеля
    tunnel_admin4: Addrs = ()                          # устройства с полным доступом из туннеля
    tunnel_ifs: Ifs = ()                               # интерфейсы AWG сервера
    udp_ports: Ports = ()                              # порты интерфейсов AWG
    open_tcp: Ports = ()                               # прочие открытые порты хоста
    open_udp: Ports = ()
    own_forward: bool = True                           # своя цепочка пересылки (policy drop)
    nat: bool = True                                   # маскарад подсетей туннеля наружу
    nat_exclude_ifs: Ifs = ()                          # куда не маскарадить
    filter: bool = True                                # False — форма только с NAT (фильтр выключен)
    peer_link_ifs: Ifs = ()                            # линки, между которыми открыт транзит
    peer_link_block: Ifs = ()                          # форма только с NAT: линки, между которыми транзит закрыт
    link_peers4: Addrs = ()                            # адреса шлюзов в линках
    link_ifs: Ifs = ()                                 # интерфейсы линков — канал только с них
    link_channel_port: PortOrNone = 0                  # порт канала; 0 — канала нет
    link_channel_extra: Ports = ()                     # прежние порты канала, открытые ещё
    admin_dns4: Addr4 | None = None                    # адрес резолвера администратора
    lan_space4: NetAny | None = None                     # пространство адресов в туннеле
    wan_ifs: Ifs = ()                                  # внешние интерфейсы
    quarantine_ifs: Ifs = ()                           # линки сопряжения
    quarantine_pairs: Annotated[tuple[Quarantine, ...], Max(HOST_IFS)] = ()
    pair_if: IfName | None = None                      # линк пары серверов
    pair_peer4: Addr4 | None = None                    # адрес второй стороны в нём
    pair_port: PortOrNone = 0                          # порт канала пары
    guest_phase: Phase = ""                            # гостевая зона резерва
    guest_udp_port: PortOrNone = 0                     # порт клона
    guest_udp_ports: Ports = ()                        # порты всех клонов
    guest_veth_if: IfName | None = None                # veth хост ↔ зона
    guest_zone4: Addr4 | None = None                   # адрес зоны в нём
    guest_zone_net4: NetAny | None = None                # его подсеть
    guest_pool4: Nets = ()                             # блоки подсетей клонов
    guest_webhook_port: PortOrNone = 0                 # порт вебхука, уходящий в зону
    tg_pool4: Nets = ()                                # пул адресов Telegram для вебхука
    guest_rf_if: IfName | None = None                  # veth РФ-трафика зоны
    guest_rf_zone4: Addr4 | None = None                # адрес зоны в нём
    relay_host4: Addr4 | None = None                   # пересылка хвоста UDP: адрес основы
    relay_port: PortOrNone = 0                         #   и её порт
    relay_udp_port: PortOrNone = 0                     # порт, который пересылается
    relay_udp_ports: Ports = ()                        # все такие порты
    probe_if: IfName | None = None                     # кворум: интерфейс с ответчиком
    probe_net4: NetAny | None = None                     # подблок линии (источники проб)
    probe_resp4: Addr4 | None = None                   # адрес ответчика
    probe_port: PortOrNone = 0                         # порт ответчика
    probe_block4: NetAny = "169.254.88.0/24"           # весь блок зондов
    zone_tg_if: IfName | None = None                   # veth выхода агентов шлюзов из зоны
    zone_tg_net4: NetAny | None = None                   # его подсеть
    tg_out4: Nets = ()                                 # набор Telegram для этого выхода
    rfp_offer4: Addr4 | None = None                    # РФ-доступ через второй сервер: адрес второй стороны
    rfp_self4: Addr4 | None = None                     #   и свой адрес в линке пары


@dataclass(frozen=True)
class HostState:
    """Файервол хоста со слов ядра и core."""
    table: bool                                        # таблица стоит в ядре
    accepted: bool                                     # принятая спецификация есть
    in_file: bool                                      # файл загрузки совпадает с принятой
    nat: bool                                          # в таблице есть маскарад
    try_left: int                                      # секунд до конца пробы; 0 — пробы нет
    # проба кончилась (срок вышел или её оборвал перезапуск core), а принятая в ядро ещё не вернулась —
    # в ядре пробная таблица; возврат повторяет такт core, снять сейчас — `host_try_end`
    try_over: bool = False


@dataclass(frozen=True)
class HostPut:
    """Итог постановки принятой таблицы."""
    changed: bool                                      # таблица поставлена в ядро и в файл загрузки (другая — или та же, которой там не было)
    try_ended: bool                                    # шла проба, и эта постановка её сняла


@dataclass(frozen=True)
class SetLive:
    """Набор таблицы хоста со слов ядра."""
    present: bool                                      # таблица и набор стоят
    elems: Annotated[tuple[NetAny, ...], Max(65536)] = ()


@dataclass(frozen=True)
class Counted:
    """Элемент динамического набора и сколько пакетов на нём насчитано."""
    addr: NetAny
    packets: int


@dataclass(frozen=True)
class Relay:
    """Пересылка хвоста UDP: стоит ли правило и сколько пакетов через него прошло."""
    present: bool
    packets: int = 0


# ── сторона шлюза ────────────────────────────────────────────────────────────

GW_SETS = 64                             # наборов в таблице защиты шлюза
GW_ELEMS = 4096                          # элементов набора с динамикой
GW_ENV_LINES = 8                         # строк `firewall.env` одной правкой
GwElem = Annotated[str, Max(253)]        # элемент набора: адрес, сеть, имя интерфейса, порт — как печатает nft


@dataclass(frozen=True)
class GwSet:
    """Набор таблицы защиты шлюза со слов ядра."""
    name: Annotated[str, Max(31)]
    elems: Annotated[tuple[GwElem, ...], Max(65536)]


@dataclass(frozen=True)
class GwPort:
    """Правило про SSH в цепочке: какой tcp dport оно держит."""
    chain: Annotated[str, Max(31)]
    port: int


@dataclass(frozen=True)
class GwTable:
    """Таблица защиты шлюза `inet awg_gw_guard`."""
    present: bool
    sets: Annotated[tuple[GwSet, ...], Max(GW_SETS)]
    chains: Annotated[tuple[Annotated[str, Max(31)], ...], Max(GW_SETS)]
    masq_ifaces: Annotated[tuple[IfName, ...], Max(64)]        # в какие интерфейсы стоит маскарад
    router_masq: Annotated[tuple[Addr4, ...], Max(64)]          # к каким адресам маскарад соседей
    ssh_ports: Annotated[tuple[GwPort, ...], Max(16)]


@dataclass(frozen=True)
class GwCount:
    name: Annotated[str, Max(31)]
    count: int


@dataclass(frozen=True)
class GwLanTable:
    """Таблица локальной сети шлюза `inet awg_lan` (терсно: без элементов наборов)."""
    present: bool
    sets: Annotated[tuple[GwCount, ...], Max(GW_SETS)]
    chains: Annotated[tuple[Annotated[str, Max(31)], ...], Max(GW_SETS)]
    lan_pkts: int                                      # «из локальной сети наружу»
    dns_pkts: int                                      # «DNS с роутера»


@dataclass(frozen=True)
class Forward:
    """Чужая цепочка `ip filter FORWARD`: её политика (None — цепочки нет) и
    наши разрешения в ней («i:awg0», «o:eth0» — прежняя обвязка iptables)."""
    policy: Annotated[str, Max(16)] | None
    accepts: Annotated[tuple[Annotated[str, Max(24)], ...], Max(64)]


@dataclass(frozen=True)
class EnvLine:
    """Строка `firewall.env`: ключ из закрытого перечня и значение по его форме."""
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(4096)]


# ── учёт РФ-трафика ──────────────────────────────────────────────────────────

ACCT_UP = "rf_up"                        # итог: из подсетей пользователей в линки шлюзов
ACCT_DN = "rf_dn"                        #   и обратно
ACCT_RFP_UP = "rfp_up"                   # РФ-доступ через второй сервер: с линка пары в линки слотов
ACCT_RFP_DN = "rfp_dn"                   #   и обратно
ACCT_RULES = 4                           # правил в цепочке: по паре на направление
ACCT_PAIR_RULES = 2                      #   и ещё два транзитных при паре серверов
ACCT_SUBNETS = 16                        # подсетей пользователей (основная и подсеть переезда — с запасом)
ACCT_DEVICES = 4096                      # устройств со своими счётчиками
ACCT_NAMES = 4 * ACCT_DEVICES            # счётчиков и элементов карты в ответе: с запасом на ушедших и чужие
ACCT_NAME = 64                           # знаков в имени счётчика; длиннее — не наш, в ответ не идёт
AcctName = Annotated[str, Max(ACCT_NAME)]


@dataclass(frozen=True)
class AcctDevice:
    """Устройство со своими счётчиками `d<id>_up`/`d<id>_dn` и его адрес в туннеле."""
    id: Annotated[int, Min(1), Max(2 ** 31 - 1)]
    addr: Addr4


@dataclass(frozen=True)
class AcctImage:
    """Таблица учёта `inet awg_bot_acct` со слов ядра, одним чтением. Словари, а
    не наборы записей: на устройство приходится по два счётчика и по два
    элемента карт, и ответ на тысячи устройств записями не уложился бы в
    пределы провода."""
    handle: int                                                    # handle таблицы — часть поколения показаний
    rules: int                                                     # правил в цепочке
    counters: Annotated[dict[str, int], Max(ACCT_NAMES)]           # имя счётчика → байты
    up: Annotated[dict[str, AcctName], Max(ACCT_NAMES)]            # адрес → имя счётчика (карта ↑)
    dn: Annotated[dict[str, AcctName], Max(ACCT_NAMES)]            # адрес → имя счётчика (карта ↓)


AcctLinks = Annotated[tuple[IfName, ...], Max(HOST_IFS)]
AcctSubnets = Annotated[tuple[Net4, ...], Max(ACCT_SUBNETS)]
AcctDevices = Annotated[tuple[AcctDevice, ...], Max(ACCT_DEVICES)]

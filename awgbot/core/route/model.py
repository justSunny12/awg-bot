"""model.py — типы договора модуля route: маркировка VPN-транзита."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.model import WARNS, Ran, Warn
from awgbot.proto.types import Addr4, IfName, Max, Min, Net4, Port, SysText

SETS: Final = 4096                              # наборов в таблице транзита
MEMBERS: Final = 1024                           # адресов в наборе устройств
RULES: Final = 2048                             # правил маркировки
SUBNETS: Final = 8                              # подсетей пользователей (в переезд их две)
DOMAINS: Final = 32768                          # доменов во всех списках резолвера одной командой
LISTS: Final = 2048                             # списков доменов (общий и личные)
SetName = Annotated[str, Max(31)]        # имя набора; форму проверяет служба хоста
Domain = Annotated[str, Max(253)]        # домен списка; форму проверяет служба хоста
Mark = Annotated[int, Min(1), Max(0x7FFFFFFF)]
TABLE_MIN, TABLE_MAX = 1, 0xFFFF         # номер таблицы маршрутизации фичи (таблицы слотов — следом за ней)
SLOT_MIN, SLOT_MAX = 1, 30               # слот шлюза: его таблица — `table + slot`, метка — бит `1 << slot`
Slot = Annotated[int, Min(SLOT_MIN), Max(SLOT_MAX)]
Table = Annotated[int, Min(TABLE_MIN), Max(TABLE_MAX - SLOT_MAX)]
# служебные таблицы ядра (default, main, local): маршрут по умолчанию в линк в таблице 254 уводит весь трафик
# хоста, а снятие слота очищает её целиком — хост без сети и без SSH-доступа. Номер, чей отрезок
# `[table, table + SLOT_MAX]` (у шлюза — сам номер) задевает их, — отказ `invalid{path: table, why: range}`
KERNEL_TABLES: Final = frozenset({253, 254, 255})
MISS_TEXT: Final = 200                   # знаков текста системы о части политики, которая не встала
UNIT_S: Final = 30.0                     # с — шаг развёртывания `unit`: вопрос systemd о юните и вопрос dpkg о пакете
STEP_S: Final = 600.0                    # с — пакет резолвера и каждый прогон скрипта развёртывания
# с — срок задания развёртывания `routeprov`: все шаги подряд, каждый до своего срока (два вопроса и четыре шага)
PROVISION_S: Final = int(2 * UNIT_S + 4 * STEP_S)
LAN_SLOT_MAX: Final = 15                        # слотов с подсетями в туннеле: по /16 на слот, шестнадцатая — служебная
LAN_ENTRIES: Final = LAN_SLOT_MAX * 64          # подсетей в таблице адресов в туннеле: у каждого слота до 64 подсетей
PROBE_TARGETS: Final = 8                        # целей зонда наружу за один вызов
PROBE_TIMEOUT_MAX: Final = 10                   # с на одну попытку зонда
PING_COUNT_MAX: Final = 5
FACT_LINE: Final = 120                          # знаков в строке факта (версия резолвера, маршрут словами)
LINK_ROUTES: Final = 64                         # подсетей маршрутов scope link одного интерфейса
Net6 = Annotated[str, Max(43)]                  # IPv6-сеть в записи CIDR, без битов хоста
DEFAULT_DEVS: Final = 16                        # устройств маршрутов по умолчанию в одном ответе


@dataclass(frozen=True)
class Rule:
    """Правило маркировки: трафик с адреса из набора устройств на адрес из
    набора назначений получает метку транзита."""
    src: SetName
    dst: SetName


@dataclass(frozen=True)
class DomainList:
    """Список доменов набора назначений: адреса ответов резолвера на эти
    домены (и их поддомены) попадают в набор."""
    name: SetName
    domains: Annotated[tuple[Domain, ...], Max(DOMAINS)]


@dataclass(frozen=True)
class SetState:
    """Набор таблицы транзита в ядре (без состава: он читается по случаю — `members`, `sizes`)."""
    name: SetName
    learned: bool                                  # набор назначений: наполняет резолвер; иначе — набор устройств


@dataclass(frozen=True)
class SetSize:
    """Сколько адресов в наборе таблицы транзита."""
    name: SetName
    count: int


@dataclass(frozen=True)
class Members:
    """Состав набора в ядре."""
    name: SetName
    addrs: tuple[Addr4, ...]


@dataclass(frozen=True)
class LanEntry:
    """Подсеть слота в таблице адресов в туннеле: номер слота, его линк,
    настоящая подсеть, двойник (та же подсеть в префиксе слота)."""
    slot: Annotated[int, Min(1), Max(LAN_SLOT_MAX)]
    link: IfName
    real: Net4
    twin: Net4


@dataclass(frozen=True)
class LanPrefix:
    """Префикс слота в туннеле (его /16 в пространстве адресов)."""
    slot: Annotated[int, Min(1), Max(LAN_SLOT_MAX)]
    prefix: Net4


@dataclass(frozen=True)
class ProbeTarget:
    """Цель зонда наружу: имя или адрес и порт TCP."""
    host: Annotated[str, Max(253)]
    port: Port


@dataclass(frozen=True)
class Probe:
    """Итог зонда: прошло ли соединение хоть к одной цели и за сколько миллисекунд."""
    ok: bool
    ms: int | None


@dataclass(frozen=True)
class SubnetRoute:
    """Маршрут подсети пользователей со слов ядра: есть ли явный, куда ведёт."""
    present: bool
    dev: IfName | None
    via: Addr4 | None
    text: Annotated[SysText, Max(FACT_LINE)]       # строка маршрута, как её напечатала программа


@dataclass(frozen=True)
class Facts:
    """Обвязка транзита со слов хоста — факты для самопроверки."""
    ip: bool                                       # `ip` есть
    dnsmasq: bool                                  # резолвер установлен
    dnsmasq_version: Annotated[str, Max(FACT_LINE)]
    nftset: bool                                   # сборка резолвера умеет наборы nftables
    resolver_unit: bool                            # юнит службы резолвера есть
    link: bool | None                              # интерфейс линка есть; не спрашивали — None
    subnets: tuple[SubnetRoute, ...]               # по подсетям запроса, в том же порядке


@dataclass(frozen=True)
class DefaultRoute:
    """Маршрут по умолчанию основной таблицы со слов ядра. `via` — первый шлюз
    записи (в том числе у первого следующего узла), только IPv4; шлюза нет
    или он не IPv4 — None."""
    present: bool
    dev: IfName | None
    via: Addr4 | None


@dataclass(frozen=True)
class GwPolicy:
    """Политика «метка → аплинк» шлюза в ядре: правило по метке в таблицу и
    маршрут по умолчанию таблицы в аплинк. У `gw_policy_put` — что поставлено
    этим вызовом."""
    rule: bool
    route: bool


PolicyPart = Literal["rule", "route", "slot_rule", "slot_route"]
PolicyMissWhy = Literal["no_link", "failed"]     # no_link — линка нет: маршрут в него не ставится


@dataclass(frozen=True)
class PolicyMiss:
    """Часть образа политики, которая на хост не встала (образ принят и так; такт повторит)."""
    part: PolicyPart
    slot: Slot | None                              # у частей слота
    why: PolicyMissWhy
    text: Annotated[SysText, Max(MISS_TEXT)] = ""  # что ответила программа


@dataclass(frozen=True)
class PolicyResult:
    """Итог правки политики: изменился ли образ и какие его части на хост не встали."""
    changed: bool
    missed: Annotated[tuple[PolicyMiss, ...], Max(SLOT_MAX * 2 + 3)]


@dataclass(frozen=True)
class SlotState:
    """Слот в ядре: стоит ли его правило, куда ведёт маршрут его таблицы."""
    slot: Slot
    rule: bool
    route: IfName | None


@dataclass(frozen=True)
class PolicyState:
    """Политика маршрутизации со слов ядра."""
    rule: bool                                     # правило «метка → таблица фичи» стоит
    route: IfName | None                           # линк маршрута по умолчанию таблицы фичи; None — маршрута нет
    slots: tuple[SlotState, ...]


@dataclass(frozen=True)
class State:
    """Транзит со слов ядра."""
    table: bool                                    # таблица стоит
    sets: tuple[SetState, ...]
    rules: int                                     # правил маркировки в ядре
    hooks: tuple[Net4, ...]                        # подсети, чей трафик заходит в маркировку: пусто — выключена
    clamps: tuple[IfName, ...]                     # линки, на которых подрезается MSS


ProvStep = Literal["unit", "apt", "host", "pin", "link"]   # шаги развёртывания по порядку
# линк обвязки, который поднимает шаг `link`: агент записывает его линком обвязки (`app.routing.gw_interface`),
# поэтому имя называется скрипту явно, а не берётся его умолчанием — иначе две стороны разошлись бы молча
LINK: Final = "awglink"
LinkKeepalive = Annotated[str, Max(11)]         # период поддержания связи линка: «25-35» или одно число


@dataclass(frozen=True)
class HostParams:
    """Значения обвязки маршрутизации хоста: подсеть пользователей основного интерфейса, адреса DNS в
    конфигах его устройств (`dns2` пуст — `None`), адрес резолвера администратора (мимо перехвата) и
    имя основного интерфейса AWG."""
    subnet: Net4
    dns1: Addr4
    dns2: Addr4 | None
    admin_dns: Addr4
    iface: IfName


@dataclass(frozen=True)
class Provisioned:
    """Исход развёртывания: на каком шаге остановилось (нет — прошли все) и исход этого
    шага (прошли все — исход последнего). `warns` — предупреждения всех прошедших шагов по
    порядку, без повторов, и при отказе позднего шага: выключенная шагом обвязки чужая служба
    остаётся выключенной, что бы ни вышло дальше (у удачи те же коды — в `ran.warns`)."""
    step: ProvStep | None
    ran: Ran[Literal["done"]]
    warns: Annotated[tuple[Warn, ...], Max(WARNS)] = ()

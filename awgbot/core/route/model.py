"""model.py — типы договора модуля route: маркировка VPN-транзита."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import Addr4, IfName, Max, Min, Net4, Port

SETS = 4096                              # наборов в таблице транзита
MEMBERS = 1024                           # адресов в наборе устройств
RULES = 2048                             # правил маркировки
SUBNETS = 8                              # подсетей пользователей (в переезд их две)
DOMAINS = 32768                          # доменов во всех списках резолвера одной командой
LISTS = 2048                             # списков доменов (общий и личные)
SetName = Annotated[str, Max(31)]        # имя набора; форму проверяет core
Domain = Annotated[str, Max(253)]        # домен списка; форму проверяет core
Mark = Annotated[int, Min(1), Max(0x7FFFFFFF)]
TABLE_MIN, TABLE_MAX = 1, 0xFFFF         # номер таблицы маршрутизации фичи (таблицы слотов — следом за ней)
SLOT_MIN, SLOT_MAX = 1, 30               # слот шлюза: его таблица — `table + slot`, метка — бит `1 << slot`
Slot = Annotated[int, Min(SLOT_MIN), Max(SLOT_MAX)]
Table = Annotated[int, Min(TABLE_MIN), Max(TABLE_MAX - SLOT_MAX)]
FAILED_LINE = 200                        # знаков в строке о неудавшейся части политики
LAN_SLOT_MAX = 15                        # слотов с подсетями в туннеле: по /16 на слот, шестнадцатая — служебная
LAN_ENTRIES = 256                        # подсетей в таблице адресов в туннеле
PROBE_TARGETS = 8                        # целей зонда наружу за один вызов
PROBE_TIMEOUT_MAX = 10                   # с на одну попытку зонда
PING_COUNT_MAX = 5
FACT_LINE = 120                          # знаков в строке факта (версия резолвера, маршрут словами)
LINK_ROUTES = 64                         # подсетей маршрутов scope link одного интерфейса
DEFAULT_DEVS = 16                        # устройств маршрутов по умолчанию в одном ответе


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
    """Набор таблицы транзита в ядре."""
    name: SetName
    count: int                                     # сколько в нём адресов
    learned: bool                                  # набор назначений: наполняет резолвер; иначе — набор устройств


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
    text: Annotated[str, Max(FACT_LINE)]           # строка маршрута словами — для человека в отказе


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


@dataclass(frozen=True)
class PolicyResult:
    """Итог правки политики: изменился ли образ и какие его части на хост не
    встали (линка нет — маршрут в него не ставится; такт повторит)."""
    changed: bool
    failed: Annotated[tuple[Annotated[str, Max(FAILED_LINE)], ...], Max(SLOT_MAX + 3)]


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
    rfpeer: Addr4 | None                           # адрес второй стороны, чьё правило линка пары стоит; нет — None


@dataclass(frozen=True)
class State:
    """Транзит со слов ядра."""
    table: bool                                    # таблица стоит
    sets: tuple[SetState, ...]
    rules: int                                     # правил маркировки в ядре
    hooks: tuple[Net4, ...]                        # подсети, чей трафик заходит в маркировку: пусто — выключена
    clamps: tuple[IfName, ...]                     # линки, на которых подрезается MSS

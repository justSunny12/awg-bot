"""sources.py — что сборке таблицы нужно знать о хосте и соседях: порт `Sources`.

Сборка решает, что ставить (какие наборы при каком фильтре, удержание адресов
имён, пересечения); факты ей приносит порт: настройки, интерфейсы и порты AWG,
линки шлюзов, карантин сопряжения, пара серверов, гостевая зона резерва,
ответчик кворума, адреса устройств администратора. Факты — как есть, без
решений: «нет» — пустая строка, ноль или `None` у целого блока.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol, Sequence


@dataclass(frozen=True)
class Pair:
    """Линк пары серверов: интерфейс, адрес второй стороны в нём, порт канала пары."""
    link: str
    peer4: str
    port: int


@dataclass(frozen=True)
class Probe:
    """Ответчик кворума на втором адресе интерфейса AWG."""
    link: str
    net4: str                                            # подблок линии — источники проб
    resp4: str
    port: int


@dataclass(frozen=True)
class ZoneTg:
    """Выход агентов шлюзов из зоны резерва в Telegram: veth, его подсеть и сети Telegram."""
    link: str
    net4: str
    out4: tuple[str, ...]


@dataclass(frozen=True)
class Zone:
    """Гостевая зона резерва в своей фазе — поля, которые эта фаза несёт; прочие
    пусты. `relay_to` — «адрес:порт» основы, как записан в состоянии зоны."""
    phase: str
    udp_port: int = 0
    udp_ports: tuple[int, ...] = ()
    veth_if: str = ""
    zone4: str = ""
    zone_net4: str = ""
    pool4: tuple[str, ...] = ()
    webhook_port: int = 0
    tg_pool4: tuple[str, ...] = ()
    rf_if: str = ""
    rf_zone4: str = ""
    relay_to: str = ""
    relay_udp_port: int = 0
    relay_udp_ports: tuple[int, ...] = ()


@dataclass(frozen=True)
class Quarantined:
    """Линк сопряжения до верного кода: адрес сервера и адрес шлюза в нём."""
    link: str
    vps4: str
    gw4: str


@dataclass(frozen=True)
class Facts:
    """Настройки и хост на момент сборки."""
    ssh_port: int
    allow: tuple[str, ...]                               # список входа из настроек
    enabled: bool                                        # фильтр включён в настройках
    open_tcp: tuple[int, ...]
    open_udp: tuple[int, ...]
    tunnel_nets4: tuple[str, ...]                        # подсети пользователей
    tunnel_ifs: tuple[str, ...]                          # интерфейсы AWG сервера
    awg_ports: tuple[int, ...]                           # порты интерфейсов AWG и линков
    zone_link_ports: tuple[int, ...]                     # порты сторон линков шлюзов основы у хоста резерва
    link_ifs: tuple[str, ...]                            # линки шлюзов
    link_peers4: tuple[str, ...]                         # адреса шлюзов в линках
    channel_port: int                                    # порт канала; 0 — линков нет
    wan_ifs: tuple[str, ...]
    admin_dns4: str = ""                                 # резолвер администратора, если поставлен
    lan_space4: str = ""                                 # пространство адресов локальных сетей в туннеле
    quarantine_ifs: tuple[str, ...] = ()
    quarantine: tuple[Quarantined, ...] = ()
    pair: Pair | None = None
    rfp_offer4: str = ""                                 # даю шлюзы второму серверу: его адрес в линке пары
    rfp_self4: str = ""                                  # беру шлюзы второго сервера: свой адрес в линке пары
    zone: Zone | None = None
    zone_tg: ZoneTg | None = None
    probe: Probe | None = None


class Sources(Protocol):
    def facts(self) -> Facts:
        """Настройки и хост. Не узнать то, без чего таблица заменила бы принятую
        неполной (внешние интерфейсы при молчащей службе хоста), — исключение:
        сборка отказывает, а не собирает."""

    def admin_addrs(self) -> Sequence[str]:
        """Адреса устройств администратора в туннеле (полный доступ из туннеля)."""

    def transit_links(self) -> Sequence[str]:
        """Линки слотов с VPN-транзитом: между ними открыт транзит линк ↔ линк."""

    def channel_extra(self) -> Sequence[int]:
        """Прежние порты канала после его смены, которые ещё держатся открытыми."""

    def held_hosts(self) -> Mapping[str, Sequence[str]]:
        """Имя списка входа → адреса, с которыми оно стоит в таблице сейчас."""

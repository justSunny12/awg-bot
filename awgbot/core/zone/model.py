"""model.py — типы договора модуля zone."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.core.iface.model import Opt, PeerState
from awgbot.core.link.model import Script
from awgbot.proto.types import Addr4, IfAddr4, IfName, Max, Min, Net4, Port, WgKey

PEERS = 4096                             # пиров у клона (как MAX_PEERS части VPN пакета)
EXTRAS = 4                               # дополнительных клонов (окно переезда профилей)
ADDRS = 64                               # адресов в списках зоны (резолвер, апстримы, устройства администратора)
KV = 64                                  # строк ответа `--plan` / `--status`
KV_VALUE = 256
STORE_MB_MAX = 4096                      # потолок хранилища гостя, как у скрипта
MEM_MB_MAX = 65536
RF_TABLE_MAX = 0xFFFF
Tool = Literal["dnsmasq", "conntrack"]   # пакеты зоны, которые ставит core
Relay = Annotated[str, Max(64)]          # «адрес:порт» основы для пересылки хвоста; форму проверяет core


@dataclass(frozen=True)
class ZoneNets:
    """Подсети и таблица зоны — из настроек агента на каждый вызов: скрипт и
    агент не должны разойтись, если умолчания сменили."""
    zone_cidr: Net4                                # veth гостя
    rf_cidr: Net4                                  # veth РФ-трафика к шлюзам резерва
    tg_cidr: Net4                                  # veth выхода агентов шлюзов в Telegram
    pool: Net4                                     # пул NETMAP подсетей клонов
    rf_table: Annotated[int, Min(1), Max(RF_TABLE_MAX)]   # таблица РФ-доступа хоста


@dataclass(frozen=True)
class ClonePeer:
    pub: WgKey
    psk: WgKey | None
    ip: Addr4                                      # ровно один адрес (/32) — инвариант пакета


@dataclass(frozen=True)
class Clone:
    """Клон интерфейса основы — параметрами части VPN пакета; конфиг собирает core."""
    name: IfName
    addr: IfAddr4
    port: Port
    priv: WgKey
    mtu: Annotated[int, Min(576), Max(9000)] | None
    opts: Annotated[tuple[Opt, ...], Max(16)]      # параметры протокола (число или диапазон)
    peers: Annotated[tuple[ClonePeer, ...], Max(PEERS)]


QuoRole = Literal["server", "gateway"]   # чья сторона зондов: каталог конфигов у роли свой, его знает core


@dataclass(frozen=True)
class QuoEnv:
    """Сторона зондов кворума и порт своего ответчика. Пространство и каталог
    конфигов — константы core по роли (агент путей не называет: запись в
    произвольный каталог ему не положена)."""
    role: QuoRole
    port: Port


@dataclass(frozen=True)
class Probe:
    """Интерфейс зонда кворума — параметрами: своя сторона и ответчик второй."""
    addr: Addr4                                    # свой адрес /32
    priv: WgKey
    opts: Annotated[tuple[Opt, ...], Max(16)]      # параметры протокола, как у сервера AWG второй стороны
    peer_pub: WgKey
    psk: WgKey | None
    allowed: Addr4                                 # адрес ответчика /32
    endpoint: Annotated[str, Max(64)]              # `хост:порт` второй стороны; форму проверяет core


@dataclass(frozen=True)
class KvLine:
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(KV_VALUE)]


__all__ = ["PEERS", "EXTRAS", "ADDRS", "KV", "STORE_MB_MAX", "MEM_MB_MAX", "Tool", "Relay", "ZoneNets", "ClonePeer",
           "Clone", "QuoEnv", "QuoRole", "Probe", "KvLine", "Script", "Opt", "PeerState"]

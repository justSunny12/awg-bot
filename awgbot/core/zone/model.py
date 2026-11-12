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

# процесс открытия резерва (`open_*`): вход — JSON одной строкой (доли кворума или код с ящиком,
# ключ пакета, настройка провайдера DNS с токеном, пул Telegram): сегодня он укладывается в
# несколько КБ, предел — с запасом на пул и провайдера
OPEN_INPUT_MAX = 64 * 1024
OPEN_LINE_MAX = 4096                     # вторая строка: конверт с ключом пакета от основы
SIZE_MAX = 1 << 40                       # байт пакета, базы, снимка: больше — заведомо мусор
OpenInput = Annotated[str, Min(1), Max(OPEN_INPUT_MAX)]
OpenLine = Annotated[str, Min(1), Max(OPEN_LINE_MAX)]
Size = Annotated[int, Min(0), Max(SIZE_MAX)]
OpenRun = Literal["none", "running", "exited"]   # юнита нет / работает / завершился (итог systemd — в `result`)
TAIL_MAX = 200                           # знаков хвоста stderr процесса открытия в ответе
CertHost = Annotated[str, Min(1), Max(253)]   # адрес (IP) или имя DNS резерва для сертификата вебхука гостя
# причины отказа `denied` досылки конверта
NOT_WAITING = "not_waiting"              # процесс открытия запущен не с ожиданием конверта или уже получил его
NOT_RUNNING = "not_running"              # процесс открытия не работает: не запускался или уже завершился
DIR = "dir"                              # `failed{why: dir, path}`: каталог зоны не создан
GUEST_USER = "awg-guest"                 # системный пользователь гостевого экземпляра (заводит скрипт зоны)
# файлы, которые агент кладёт гостю при живом госте (`guest_put`): каталог, предел и права — у core
GuestFile = Literal["rep.bin", "tg_pool.json", "tg_take"]
USER = "user"                            # `failed{why: user}`: пользователя гостевого экземпляра на хосте нет
GUEST = "guest"                          # `busy{why: guest}`: гостевой экземпляр работает — хранилище не трогается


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


@dataclass(frozen=True)
class OpenState:
    """Юнит процесса открытия со слов systemd. `code` — код завершения так, как
    его отдавал запускающему `systemd-run --pipe`: итог `success` — 0, выход с
    кодом — этот код, сигнал — 255, прочее — 1; не завершился — `None`.
    `tail` — последние строки его stderr (до трёх, через « · »)."""
    run: OpenRun
    code: Annotated[int, Min(0), Max(255)] | None
    result: Annotated[str, Max(32)]
    tail: Annotated[str, Max(TAIL_MAX)]


@dataclass(frozen=True)
class WebhookCert:
    """Где лёг сертификат вебхука гостя: закрытый ключ (0600) и сертификат —
    в хранилище гостя."""
    key: Annotated[str, Max(256)]
    cert: Annotated[str, Max(256)]


__all__ = ["PEERS", "EXTRAS", "ADDRS", "KV", "STORE_MB_MAX", "MEM_MB_MAX", "Tool", "Relay", "ZoneNets", "ClonePeer",
           "Clone", "QuoEnv", "QuoRole", "Probe", "KvLine", "Script", "Opt", "PeerState", "OPEN_INPUT_MAX",
           "OPEN_LINE_MAX", "SIZE_MAX", "OpenInput", "OpenLine", "Size", "OpenRun", "OpenState", "TAIL_MAX",
           "CertHost", "WebhookCert", "NOT_WAITING", "NOT_RUNNING", "DIR", "GuestFile", "USER", "GUEST", "GUEST_USER"]

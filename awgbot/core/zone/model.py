"""model.py — типы договора модуля zone: гостевая зона резерва, процесс открытия резерва,
зонды кворума (обе роли).

Размеры зоны (константы и чистые функции ниже) — договор: их вправе звать агент, чтобы
назвать размеры в вызове и показать их человеку; правило верха по памяти хоста —
закрытое службы хоста (`core/zone/memcap.py`). Пути зоны, имена её юнитов,
пространств и пользователя гостевого экземпляра — закрытое (`core/zone/_res.py`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.fw.model import Phase
from awgbot.core.iface.model import Mtu, Opt, PeerState
from awgbot.core.unit.model import UnitResult
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Max, Min, Moment, Net4, Port, SysText, WgKey, WgPriv

PEERS: Final = 4096                      # пиров у клона (как предел образа интерфейса)
EXTRAS: Final = 4                        # дополнительных клонов (окно переезда профилей)
ADDRS: Final = 64                        # адресов в списках зоны (резолвер, апстримы, устройства администратора)
OPTS: Final = 16                         # параметров протокола у клона и зонда
QUO_IFACES: Final = 64                   # интерфейсов зондов в ответе
MEM_MB_MAX: Final = 65536
RF_TABLE_MAX: Final = 0xFFFF
TAKE_S: Final = 240                      # с — задание `zone` (подъём клона)
TOOLS_S: Final = 1200                    # с — задание `apt` (пакеты зоны)
TAIL_MAX: Final = 200                    # знаков хвоста stderr процесса открытия в ответе

# ── размеры зоны: константы и чистые функции договора ────────────────────────
OPEN_MEM_FLOOR_MB: Final = 192           # процесс открытия: нижняя граница потолка памяти
GUEST_PROC_MB: Final = 288               # вес процесса гостя без базы
GUEST_MEM_FLOOR_MB: Final = 400          # потолок гостя без базы; скрипт зоны ниже не ставит
STORE_FLOOR_MB: Final = 32               # хранилище гостя: нижняя граница (скрипт зоны ниже не ставит)
STORE_CEIL_MB: Final = 4096              # и верх: больше — заведомо мусор
STORE_MB_MAX: Final = STORE_CEIL_MB
GUEST_HOST_KEEP_MB: Final = 256          # столько памяти хоста гостю не отдаётся: службы самого резерва
DB_SIZE_CEIL: Final = STORE_CEIL_MB * 1024 * 1024   # байт базы больше — заведомо мусор: размер не известен
SIZE_MAX: Final = 1 << 40                # байт пакета, базы, снимка во входе процесса открытия
Size = Annotated[int, Min(0), Max(SIZE_MAX)]


def store_mb(db_bytes: int) -> int:
    """Размер хранилища гостя (tmpfs) по базе, с которой он стартует: до трёх копий базы
    сразу, в пределах `STORE_FLOOR_MB`…`STORE_CEIL_MB`."""
    # база, подменённая снимком, остаётся рядом, и временная копия для снимка; 16 МБ — WAL, списки, конфиги
    return min(STORE_CEIL_MB, max(STORE_FLOOR_MB, 16 + 3 * -(-max(0, int(db_bytes)) // (1 << 20))))


def guest_need_mb(db_bytes: int) -> int:
    """Вес гостя в работе: процесс и копия базы в памяти, плюс хранилище. Столько памяти
    нужно серверу, чтобы принять пользователей второй стороны."""
    # страницы tmpfs числятся в памяти записавшего и без свопа не вытесняются: хранилище — целиком
    return GUEST_PROC_MB + -(-max(0, int(db_bytes)) // (1 << 20)) + store_mb(db_bytes)


def guest_memory_mb(db_bytes: int) -> int:
    """Потолок памяти гостя (MemoryMax юнита): `guest_need_mb` с запасом на всплеск, не
    ниже `GUEST_MEM_FLOOR_MB`. Верх по памяти хоста ставит служба хоста при записи юнита."""
    # четверть сверху — на всплеск: MemoryHigh скрипт зоны ставит в 4/5 потолка, не ниже веса
    return max(GUEST_MEM_FLOOR_MB, -(-guest_need_mb(db_bytes) * 5 // 4))


def open_memory_mb(pkg_bytes: int, db_bytes: int = 0, rep_bytes: int = 0) -> int:
    """Потолок памяти процесса открытия по размерам пакета, базы и снимка, не ниже
    `OPEN_MEM_FLOOR_MB`."""
    # в памяти разом — до четырёх копий сжатого (файл пакета и снимка, срез шифротекста, расшифровка) и база
    # в хранилище с журналом поверх неё; 128 МБ — интерпретатор с библиотеками и прочее
    def mb(n: int) -> int:
        return -(-max(0, int(n)) // (1 << 20))
    return max(OPEN_MEM_FLOOR_MB, 128 + 4 * (mb(pkg_bytes) + mb(rep_bytes)) + 2 * mb(db_bytes))


# ── входы и итоги ─────────────────────────────────────────────────────────────
Tool = Literal["dnsmasq", "conntrack"]   # пакеты зоны, которые ставит служба хоста
Relay = Annotated[str, Max(64)]          # «адрес:порт» основы для пересылки хвоста; форму проверяет служба хоста
StoreKind = Literal["tmpfs-noswap", "ramfs"]
Cake = Literal["", "absent", "kept", "on", "off"]   # CAKE на внешнем интерфейсе: не трогали / нет / чужой / поставлен / снят
# почему подсети клонов идут маскарадом, а не блоками: ядро отвергло блоки, пул не разобран, пул не вмещает подсети
NetmapWhy = Literal["", "kernel", "pool", "bad_pool"]
OpenRun = Literal["none", "running", "exited"]   # юнита процесса открытия нет / работает / завершился
# файлы, которые агент кладёт гостю (`guest_put`): каталог, предел и права — у службы хоста
GuestFile = Literal["rep.bin", "tg_pool.json", "tg_take"]
# файлы гостя, которые агент хоста читает (`guest_get`): снимок реплики на диске гостя и
# файл вебхука в его хранилище
GuestRead = Literal["rep.bin", "webhook.json"]
QuoRole = Literal["server", "gateway"]   # чья сторона зондов: каталог конфигов у роли свой, его знает служба хоста

# процесс открытия резерва (`open_*`): вход — JSON одной строкой (доли кворума или код с
# ящиком, ключ пакета, настройка провайдера DNS с токеном, пул Telegram); предел — с запасом
OPEN_INPUT_MAX: Final = 64 * 1024
OPEN_LINE_MAX: Final = 4096              # вторая строка: конверт с ключом пакета от основы
OpenInput = Annotated[str, Min(1), Max(OPEN_INPUT_MAX)]
OpenLine = Annotated[str, Min(1), Max(OPEN_LINE_MAX)]
CertHost = Annotated[str, Min(1), Max(253)]   # адрес (IP) или имя DNS резерва для сертификата вебхука гостя


@dataclass(frozen=True)
class ZoneNets:
    """Подсети и таблица зоны — из настроек агента на каждый вызов: скрипт и агент не
    должны разойтись, если умолчания сменили."""
    zone_cidr: Net4                                # veth гостя
    rf_cidr: Net4                                  # veth РФ-трафика к шлюзам резерва
    tg_cidr: Net4                                  # veth выхода агентов шлюзов в Telegram
    pool: Net4                                     # пул NETMAP подсетей клонов
    rf_table: Annotated[int, Min(1), Max(RF_TABLE_MAX)]   # таблица РФ-доступа хоста


@dataclass(frozen=True)
class ClonePeer:
    pub: WgKey
    psk: WgPriv | None
    ip: Addr4                                      # ровно один адрес (/32) — инвариант пакета


@dataclass(frozen=True)
class Clone:
    """Клон интерфейса основы — параметрами части VPN пакета (те же поля, что у
    `iface.IfaceImage`); конфиг собирает служба хоста."""
    name: IfName
    addr: IfAddr4
    port: Port
    priv: WgPriv
    mtu: Mtu | None
    opts: Annotated[tuple[Opt, ...], Max(OPTS)]
    peers: Annotated[tuple[ClonePeer, ...], Max(PEERS)]


@dataclass(frozen=True)
class QuoEnv:
    """Сторона зондов кворума и порт своего ответчика. Пространство и каталог конфигов —
    закрытое службы хоста по роли."""
    role: QuoRole
    port: Port


@dataclass(frozen=True)
class Probe:
    """Интерфейс зонда кворума — параметрами: своя сторона и ответчик второй."""
    addr: Addr4                                    # свой адрес /32
    priv: WgPriv
    opts: Annotated[tuple[Opt, ...], Max(OPTS)]    # параметры протокола, как у сервера AWG второй стороны
    peer_pub: WgKey
    psk: WgPriv | None
    allowed: Addr4                                 # адрес ответчика /32
    endpoint: Annotated[str, Max(64)]              # `хост:порт` второй стороны; форму проверяет служба хоста


@dataclass(frozen=True)
class Plan:
    """Что хост даёт зоне — до её подъёма."""
    store: StoreKind
    cake: bool
    netns: bool
    awg: bool
    webhook_port: Port | None                      # свободный порт вебхука из допустимых; нет — None
    zone: bool                                     # оболочка уже стоит
    dnsmasq: bool
    conntrack: bool
    python: bool


@dataclass(frozen=True)
class Netmap:
    """Подсеть клона и блок пула, которым её устройства выходят из зоны."""
    net: Net4
    block: Net4


@dataclass(frozen=True)
class ZoneState:
    """Состояние зоны, записанное скриптом зоны при последних действиях над ней, — чтением
    файла, без программ. Зоны не поднимали — `phase=""`, остальное по умолчанию."""
    phase: Phase
    zone: bool                                     # оболочка записана как поднятая
    iface: IfName | None                           # клон
    ifaces: Annotated[tuple[IfName, ...], Max(EXTRAS + 1)]
    ports: Annotated[tuple[Port, ...], Max(EXTRAS + 1)]
    zone_cidr: Net4 | None
    zone_rf_cidr: Net4 | None
    zone_tg_cidr: Net4 | None
    tg: bool                                       # veth выхода агентов шлюзов в Telegram стоит
    netmap: Annotated[tuple[Netmap, ...], Max(EXTRAS + 1)]
    netmap_why: NetmapWhy
    netmap_miss: Annotated[tuple[IfName, ...], Max(EXTRAS + 1)]
    admin: Annotated[tuple[Addr4, ...], Max(ADDRS)]
    probe_addr: IfAddr4 | None                     # второй адрес клона под ответчик кворума
    probe_net: Net4 | None
    probe_port: Port | None
    cake: Cake
    webhook_port: Port | None
    relay_to: Relay | None
    taken_at: Moment | None
    serving_at: Moment | None
    relay_at: Moment | None
    wiped_at: Moment | None


@dataclass(frozen=True)
class ZoneLive:
    """Зона со слов ядра и systemd — сейчас."""
    zone: bool                                     # пространство есть
    tg: bool                                       # veth выхода в Telegram поднят
    store: bool                                    # хранилище гостя смонтировано
    guest: bool                                    # юнит гостя активен
    rep: bool                                      # снимок реплики лежит на диске гостя


@dataclass(frozen=True)
class GuestSizes:
    """Размеры, по которым агент называет потолок памяти и размер хранилища гостя. Файл снимка
    без открытого заголовка своего формата снимком не считается: `rep` и `rep_db` — оба 0 (его
    не прочтёт и процесс открытия)."""
    db: Bytes                                      # база гостя в хранилище (занятое место); нет — 0
    rep: Bytes                                     # место, занятое файлом снимка (не его длина); нет — 0
    rep_db: Bytes                                  # размер базы внутри снимка (открытый заголовок); не узнать — 0


@dataclass(frozen=True)
class QuoIface:
    name: IfName
    conf: bool                                     # конфиг зонда лежит
    up: bool                                       # интерфейс в ядре
    handshake_age: Annotated[int, Min(0)] | None   # секунд с последнего рукопожатия; не было — None


@dataclass(frozen=True)
class QuoState:
    ns: bool                                       # пространство зондов есть
    ifaces: Annotated[tuple[QuoIface, ...], Max(QUO_IFACES)]


@dataclass(frozen=True)
class OpenState:
    """Юнит процесса открытия со слов systemd. `code` — код завершения так, как его отдавал
    запускающему `systemd-run --pipe`: итог `success` — 0, выход с кодом — этот код, сигнал
    — 255, прочее — 1; не завершился — `None`. `tail` — последние строки его stderr (до
    трёх, через « · »)."""
    run: OpenRun
    code: Annotated[int, Min(0), Max(255)] | None
    result: UnitResult
    tail: Annotated[SysText, Max(TAIL_MAX)]


@dataclass(frozen=True)
class WebhookCert:
    """Где лёг сертификат вебхука гостя: закрытый ключ (0600) и сертификат — в хранилище
    гостя; пути — как их увидит гость в своём процессе."""
    key: Annotated[str, Max(256)]
    cert: Annotated[str, Max(256)]


ZoneHow = Literal["done"]
StoreHow = StoreKind
QuoUpHow = Literal["up", "same"]                   # same — интерфейс стоял с тем же конфигом, обновлена только таблица
QuoHow = Literal["done"]

__all__ = ["PEERS", "EXTRAS", "ADDRS", "OPTS", "QUO_IFACES", "MEM_MB_MAX", "RF_TABLE_MAX", "TAKE_S", "TOOLS_S",
           "TAIL_MAX", "OPEN_MEM_FLOOR_MB", "GUEST_PROC_MB", "GUEST_MEM_FLOOR_MB", "STORE_FLOOR_MB", "STORE_CEIL_MB",
           "STORE_MB_MAX", "GUEST_HOST_KEEP_MB", "DB_SIZE_CEIL", "SIZE_MAX", "Size", "store_mb", "guest_need_mb",
           "guest_memory_mb", "open_memory_mb", "Tool", "Relay", "StoreKind", "Cake", "NetmapWhy", "UnitResult",
           "OpenRun", "GuestFile", "GuestRead", "QuoRole", "OPEN_INPUT_MAX", "OPEN_LINE_MAX", "OpenInput",
           "OpenLine", "CertHost", "ZoneNets", "ClonePeer", "Clone", "QuoEnv", "Probe", "Plan", "Netmap",
           "ZoneState", "ZoneLive", "GuestSizes", "QuoIface", "QuoState", "OpenState", "WebhookCert", "ZoneHow",
           "StoreHow", "QuoUpHow", "QuoHow", "PeerState"]

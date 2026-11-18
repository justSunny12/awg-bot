"""model.py — типы договора модуля iface: интерфейсы AWG хоста."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.job.model import Started
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Max, Min, Net4, Port, WgKey, WgPriv

PEER_NETS: Final = 16                    # разрешённых адресов у одного пира
OPT_VALUE: Final = 8192                  # знаков в значении параметра протокола (`I1` — длинная строка байтов)
LINE_VALUE: Final = 1024                 # знаков в значении строки `Address` или `AllowedIPs`, отдаваемой как записана
ALLOWED_LIVE: Final = 16                 # сетей в `AllowedIPs` пира, которые ставятся в ядро одной командой
LINKS: Final = 256                       # интерфейсов хоста с адресами IPv4, отдаваемых за один вопрос
ENDPOINT: Final = 64                     # знаков в адресе второй стороны «хост:порт»
OPTS: Final = 16                         # параметров протокола в образе интерфейса
IMAGE_PEERS: Final = 4096                # пиров в образе интерфейса (как предел клона зоны)
# Пределы — с запасом над живыми хостами (интерфейс сервера, второй под переезд, линки слотов,
# линк пары и к резерву); больше — отказ `limit`, а не обрезка: обрезанный перечень собрал бы
# таблицу файервола без портов отрезанных интерфейсов
CONFS: Final = 32                        # конфигов в каталоге AWG, отдаваемых одним вопросом
WATCH_MAX: Final = 10                    # с — дольше длинное чтение правки конфига не ждёт
QUIET_S: Final = 1                       # с тишины после последней записи: правка идёт не одним write
DEFINE_S: Final = 180                    # с — срок задания `ifdefine`
Endpoint = Annotated[str, Max(ENDPOINT)] # адрес второй стороны пира: `адрес:порт`, `[адрес6]:порт`; форму проверяет служба хоста
SubnetPrefix = Annotated[str, Max(11)]   # первые три октета подсети интерфейса, `10.8.2`; форму проверяет служба хоста
ConfStage = Literal["live", "next"]      # конфиг интерфейса или его новые ключи до смены (`<имя>.conf.next`)
ConfRev = Annotated[str, Min(1), Max(64)]   # отметка состояния конфига: непрозрачна, сравнивается на равенство
Mtu = Annotated[int, Min(576), Max(9000)]


@dataclass(frozen=True)
class ConfHead:
    """Открытое из конфига интерфейса в каталоге AWG — без ключей и пиров."""
    name: IfName
    port: int | None                               # первое `ListenPort = <цифры>` как записано; нет — нет
    table_off: bool                                # `Table = off`: так выглядит линк, таблицу интерфейса сервера ведёт awg-quick
    joining: bool                                  # штамп сопряжения в первых строках
    addrs: tuple[Annotated[str, Max(LINE_VALUE)], ...]   # значения строк `Address` как записаны


@dataclass(frozen=True)
class Handshake:
    """Рукопожатия интерфейса со слов ядра: есть ли интерфейс в ядре и время
    последнего рукопожатия среди его пиров (секунды эпохи); не было — нет."""
    present: bool
    at: int | None


@dataclass(frozen=True)
class LinkAddrs:
    """Интерфейс хоста и его адреса IPv4 со слов ядра (с длиной префикса)."""
    name: IfName
    addrs: tuple[IfAddr4, ...]


@dataclass(frozen=True)
class PeerState:
    """Пир интерфейса со слов ядра."""
    pub: WgKey
    endpoint: Annotated[str, Max(64)] | None      # откуда пришёл последний пакет: «адрес:порт»; не подключался — нет
    allowed: tuple[Net4, ...]                      # разрешённые адреса пира
    handshake: int | None                          # время последнего рукопожатия, секунды эпохи; не было — нет
    rx: Bytes                                      # байт принято от пира
    tx: Bytes                                      # байт отправлено пиру
    keepalive: int | None                          # период поддержания связи, с; выключен — нет


@dataclass(frozen=True)
class Peer:
    """Пир, которого кладут в конфиг интерфейса."""
    pub: WgKey
    psk: WgPriv | None                             # общий ключ пира; нет — без него
    ips: Annotated[tuple[Net4, ...], Max(PEER_NETS)]


@dataclass(frozen=True)
class ConfPeer:
    """Пир из конфига интерфейса — без ключей связи."""
    pub: WgKey
    ips: tuple[Net4, ...]                          # разрешённые адреса IPv4 (негодное и не IPv4 пропущено)
    allowed: tuple[Annotated[str, Max(LINE_VALUE)], ...] = ()   # строки `AllowedIPs` как записаны: значение каждой


@dataclass(frozen=True)
class Opt:
    """Параметр протокола интерфейса (`Jc`, `H1`, `I1`…) как в его конфиге."""
    key: Annotated[str, Max(32)]
    value: Annotated[str, Max(OPT_VALUE)]


@dataclass(frozen=True)
class Params:
    """Что нужно конфигам устройств от интерфейса. Открытый ключ выведен из
    закрытого; закрытый служба хоста наружу не отдаёт."""
    pub: WgKey
    port: Port | None                              # порт приёма; в конфиге не задан — нет
    opts: tuple[Opt, ...]                          # параметры протокола, заданные в конфиге (пустое значение — тоже)


@dataclass(frozen=True)
class ConfChange:
    """Состояние конфига интерфейса для слежения за правкой мимо службы хоста."""
    rev: ConfRev
    foreign: bool                                  # с отметки `seen` конфиг мог измениться мимо службы хоста
    known: bool                                    # служба хоста знает свои записи с `seen`: `foreign` — ручная правка


@dataclass(frozen=True)
class Defined:
    """Итог задания `define`: создан ли конфиг (нет — он уже был и не тронут) и порт приёма."""
    created: bool
    port: Port


@dataclass(frozen=True)
class IfacePeer:
    """Пир интерфейса целиком, с общим ключом — для образа интерфейса."""
    pub: WgKey
    psk: WgPriv | None
    ip: Addr4                                      # ровно один адрес (/32)


@dataclass(frozen=True)
class IfaceImage:
    """Интерфейс сервера параметрами, с ключами: то, из чего второй сервер поднимает клон
    (`zone.Clone` — те же поля). Секрет."""
    name: IfName
    addr: IfAddr4
    port: Port
    priv: WgPriv
    mtu: Mtu | None
    opts: Annotated[tuple[Opt, ...], Max(OPTS)]
    peers: Annotated[tuple[IfacePeer, ...], Max(IMAGE_PEERS)]


DefineHow = Literal["created", "exists"]

__all__ = ["PEER_NETS", "OPT_VALUE", "LINE_VALUE", "ALLOWED_LIVE", "LINKS", "ENDPOINT", "OPTS", "IMAGE_PEERS", "CONFS",
           "WATCH_MAX", "QUIET_S", "DEFINE_S", "Endpoint", "SubnetPrefix", "ConfStage", "ConfRev",
           "Mtu", "ConfHead", "Handshake", "LinkAddrs", "PeerState", "Peer", "ConfPeer", "Opt", "Params",
           "ConfChange", "Defined", "IfacePeer", "IfaceImage", "DefineHow", "Started"]

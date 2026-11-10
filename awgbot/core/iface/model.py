"""model.py — типы договора модуля iface."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import IfAddr4, IfName, Max, Net4, Port, WgKey

PEER_NETS = 16                           # разрешённых адресов у одного пира
OPT_VALUE = 8192                         # знаков в значении параметра протокола (`I1` — длинная строка байтов)
LINE_VALUE = 1024                        # знаков в значении строки `Address` или `AllowedIPs`, отдаваемой как записана
ALLOWED_LIVE = 16                        # сетей в `AllowedIPs` пира, которые ставятся в ядро одной командой
LINKS = 256                              # интерфейсов хоста с адресами IPv4, отдаваемых за один вопрос
ENDPOINT = 64                            # знаков в адресе второй стороны «хост:порт»
Endpoint = Annotated[str, Max(ENDPOINT)] # адрес второй стороны пира: `адрес:порт`, `[адрес6]:порт`; форму проверяет core
# Чьи строки `PostUp` core снимает из конфига интерфейса: закрытый перечень прежней обвязки. Слово
# от соседа меткой не становится — иначе той же командой снимались бы строки awg-quick самого сервера.
POSTUP_MARKERS = frozenset({"AWGBOT_SSH"})        # страж прежних ворот SSH (цепочка iptables с этим именем)
PostUpMarker = Annotated[str, Max(32)]
SubnetPrefix = Annotated[str, Max(11)]   # первые три октета подсети интерфейса, `10.8.2`; форму проверяет core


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
    rx: int                                        # байт принято от пира
    tx: int                                        # байт отправлено пиру
    keepalive: int | None                          # период поддержания связи, с; выключен — нет


@dataclass(frozen=True)
class Peer:
    """Пир, которого кладут в конфиг интерфейса."""
    pub: WgKey
    psk: WgKey | None                              # общий ключ пира; нет — без него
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
    закрытого; закрытый core наружу не отдаёт."""
    pub: WgKey
    port: Port | None                              # порт приёма; в конфиге не задан — нет
    opts: tuple[Opt, ...]                          # параметры протокола, заданные в конфиге (пустое значение — тоже)

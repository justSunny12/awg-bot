"""model.py — типы договора gw.lan: VPN-транзит локальной сети шлюза (без своих доменов — `gw.own`, без SMB —
`gw.svc`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Addr4, IfName, Moment, Net4, SysText
from awgbot.proto.types import Count



@dataclass(frozen=True)
class Transit:
    """VPN-транзит по последнему такту: интерфейс и адрес в локальной сети, подсеть, резолвер, аплинк, списки
    (доменов, подсетей, когда обновлены — позднее из итога помощника и подтверждения сервера), пакеты с роутера.
    Счётчик, который служба хоста на такте не отдала (`domains`, `nets` — итог списков; `lan_pkts` — таблица
    `awg_lan`), — `None`: «не прочитано», а не «списков нет» и не «роутер молчит»."""
    iface: IfName | None
    addr: Addr4 | None
    subnet: Net4 | None
    resolver: Addr4 | None
    uplink: IfName | None
    domains: Count | None
    nets: Count | None
    updated_at: Moment | None
    lan_pkts: Count | None
    at: Moment


@dataclass(frozen=True)
class Seat:
    """Адрес шлюза на интерфейсе, где бывает локальная сеть, и его подсеть."""
    net: Net4
    addr: Addr4


@dataclass(frozen=True)
class Router:
    """Для рецепта роутера: подсеть локальной сети и адрес шлюза в ней (не узнать — `None`). `seats` — где
    шлюз стоит сам, интерфейс маршрута по умолчанию первым: есть и до того, как подсеть ему назвали; не узнать —
    `None`."""
    net: Net4 | None
    addr: Addr4 | None
    seats: tuple[Seat, ...] | None = None


# channel — фиды возит канал, своя задача никуда не ходила (кнопка качает всегда — операция этого кода сейчас не
# отдаёт); busy — задание списков уже идёт; no_helper — помощника
# списков нет; failed — помощник отказал (`detail`)
RefreshWhy = Literal["", "channel", "busy", "no_helper", "failed"]


@dataclass(frozen=True)
class Lists:
    """Итог обновления списков."""
    ok: bool
    why: RefreshWhy = ""
    detail: SysText = ""


LISTS_EVERY_S: Final = 6 * 3600                  # своя задача списков; сдвиг 40 %, первый — через 2–5 мин
FEEDS_FRESH_S: Final = 12 * 3600                 # сессии нет, а контакт канала по фидам был не раньше — такт молчит
FAILS_TO_TELL: Final = 2                         # провалов подряд — событие
ROUTER_SILENT_S: Final = 24 * 3600               # счётчики с роутера не растут дольше — проверка красная
SETTINGS: Final = ()

__all__ = ["FAILS_TO_TELL", "FEEDS_FRESH_S", "LISTS_EVERY_S", "Lists", "ROUTER_SILENT_S", "RefreshWhy",
           "Router", "SETTINGS", "Seat", "Transit"]

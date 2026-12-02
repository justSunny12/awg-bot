"""Провод: рукопожатие туннеля — общий факт двух моделей хоста, а не поле одной из них.

Линк слота живёт между линком сервера (`LinkHost`) и линком шлюза, аплинк — между устройством слота на интерфейсе
сервера и аплинком шлюза. Рукопожатие случается, когда обе стороны подняты и ключи парные; кто прав о парности —
решает провод по состоянию обеих моделей на момент события, а не по порядку вызовов.

Перезапуск интерфейса (`kick`) с парными ключами — рукопожатие «сейчас» по часам мира: иначе пробы шлюза после
постановки линка и аплинка ждали бы свежего рукопожатия настоящие минуты. Перезапуск с непарными ключами или при
перерезанном проводе — нового рукопожатия нет, прежнее остаётся и стареет. Дальше момент двигает только мир: `beat(момент)` — «туннель
рукопожался тогда», `cut()` / `mend()` — падение и возврат. Сессии агентов — настоящие потоки, а провод читают и они, и
мир: состояние провода под замком.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from awgbot.agent.wire.keys import pubkey_of
from awgbot.core.link.model import Conf

from .host_link import wg_key

if TYPE_CHECKING:
    from .host import ServerHost
    from .host_gw import GatewayHost


class Wire:
    """Один туннель между двумя хостами. `paired` — подняты ли обе стороны и парны ли их ключи сейчас; `seen` —
    куда ещё положить момент рукопожатия (сторона, которая читает его своим полем, а не с провода)."""

    def __init__(self, now: Callable[[], int], paired: Callable[[], bool],
                 seen: Callable[[int], None] | None = None) -> None:
        self._now = now
        self._paired = paired
        self._seen = seen
        self._lock = threading.Lock()
        self._at: int | None = None
        self._cut = False

    def handshake(self) -> int | None:
        """Последнее рукопожатие (секунды эпохи); не было со времени подъёма — `None`."""
        with self._lock:
            return self._at

    def through(self) -> bool:
        """Трафик по туннелю проходит сейчас: провод цел, обе стороны подняты и ключи парны."""
        with self._lock:
            return not self._cut and self._paired()

    def kick(self) -> None:
        """Сторона перезапустила интерфейс: свежий интерфейс рукопожимается сразу, если есть с кем. Не с кем —
        последнее рукопожатие остаётся прежним и стареет: ядро помнит его до нового, а обнулённое закрыло бы
        сессию слота тактом живости раньше, чем в работе."""
        with self._lock:
            if not self._cut and self._paired():
                self._mark(self._now())

    def beat(self, at: int) -> None:
        """Мир: туннель рукопожался в момент `at`. Перерезан, сторона опущена или ключи не парны — не двигается."""
        with self._lock:
            if not self._cut and self._paired():
                self._mark(at)

    def cut(self) -> None:
        """Мир: провод перерезан — последнее рукопожатие остаётся, новых нет."""
        with self._lock:
            self._cut = True

    def mend(self) -> None:
        """Мир: провод снова цел; рукопожатие — со следующего `beat` или перезапуска."""
        with self._lock:
            self._cut = False

    def _mark(self, at: int) -> None:
        self._at = at
        if self._seen is not None:
            self._seen(at)


@dataclass
class Wires:
    """Провода одного шлюза до сервера: линк слота и аплинк."""
    link: Wire
    uplink: Wire

    def beat(self, at: int) -> None:
        """Оба туннеля рукопожались в момент `at` (панели шлюза: аплинк бьётся вместе с линком)."""
        self.link.beat(at)
        self.uplink.beat(at)


def _line(conf: Conf | None, section: str, key: str) -> str | None:
    if conf is None:
        return None
    return next((str(ln.value) for ln in conf.lines if ln.section == section and ln.key == key), None)


def uplink_pub(conf: Conf | None) -> str | None:
    """Открытый ключ, которым аплинк шлюза представляется серверу: из закрытого ключа его конфига."""
    priv = _line(conf, "Interface", "PrivateKey")
    if priv is None:
        return None
    try:
        return pubkey_of(priv)
    except ValueError:
        return None


def connect(server: "ServerHost", gateway: "GatewayHost", iface: str, now: Callable[[], int]) -> Wires:
    """Провода шлюза до сервера по линку слота `iface`; обе модели с этого момента читают рукопожатие с проводов.

    Линк парен, когда слот на сервере поднят, линк шлюза поднят и стоит на живой паре ключей слота: закрытый ключ
    шлюза — тот, что сервер выдал живой парой, ключ сервера — её же (сверка по заглушкам `wg_key`). Аплинк парен,
    когда интерфейс сервера поднят, аплинк шлюза стоит и его открытый ключ — среди пиров интерфейса сервера; момент
    рукопожатия аплинка сервер видит у этого пира."""
    links = server.links

    def link_paired() -> bool:
        st = links.slots.get(iface)
        conf = gateway.join.conf
        if st is None or not st.up or not gateway.link_up or conf is None:
            return False
        return (_line(conf, "Interface", "PrivateKey") == wg_key(st.live.gw)
                and _line(conf, "Peer", "PublicKey") == wg_key(st.live.srv))

    def uplink_paired() -> bool:
        pub = uplink_pub(gateway.join.uplink_now())
        return server.up and pub is not None and pub in server.peers

    def uplink_seen(at: int) -> None:
        pub = uplink_pub(gateway.join.uplink_now())
        if pub is not None and pub in server.peers:
            server.peers[pub].handshake = at

    wires = Wires(link=Wire(now, link_paired), uplink=Wire(now, uplink_paired, uplink_seen))
    links.wires[iface] = wires.link
    gateway.link_wire, gateway.uplink_wire = wires.link, wires.uplink
    return wires


__all__ = ["Wire", "Wires", "connect", "uplink_pub"]

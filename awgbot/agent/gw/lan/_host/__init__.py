"""_host — сторона хоста модуля gw.lan: помощник списков VPN-транзита (`lan.lists_refresh` → ожидание задания,
`lan.lists_state`, `lan.feed_put`), таблица `awg_lan` (`fw.gw_lan_table`), адреса интерфейсов (`iface.addrs_all`),
апстримы своего резолвера (`dns.upstreams`), юнит резолвера (`unit.state` dnsmasq) и что обвязка записала о
локальной сети при последнем применении (`link.gw_state`: интерфейс, отказ раздела).

Отказ службы хоста — `kernel.host.HostRefused` как есть: «не узнать» — не «таблицы нет» и не «списки пусты».
Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.dns.model import Upstream
from awgbot.core.fw.model import GwLanTable
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job.model import JobHow
from awgbot.core.lan.model import FeedName, ListsState
from awgbot.core.link.model import GwState
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState


class Host(Protocol):
    def lists_refresh(self, from_feed: bool) -> Ran[JobHow]:
        """Обновить списки заданием и дождаться итога (`from_feed` — фиды из каталога, не качать)."""
        ...

    def lists_state(self) -> ListsState:
        """Итог последнего прогона помощника списков."""
        ...

    def feed_put(self, name: FeedName, data: bytes) -> None:
        """Положить фид в каталог фидов шлюза."""
        ...

    def lan_table(self) -> GwLanTable:
        """Таблица `awg_lan` терсно, со счётчиками «наружу» и «DNS с роутера»."""
        ...

    def addrs(self) -> Sequence[LinkAddrs]:
        """Интерфейсы хоста с их адресами IPv4."""
        ...

    def upstreams(self) -> Sequence[Upstream]:
        """Апстримы своего резолвера и их счётчики (запрос наружу не уходит)."""
        ...

    def resolver(self) -> UnitState:
        """Юнит резолвера локальной сети (dnsmasq)."""
        ...

    def plumbing(self) -> GwState:
        """Что обвязка записала при последнем применении."""
        ...


__all__ = ["Host"]

"""_host — сторона хоста модуля gw.lan: помощник списков VPN-транзита (`lan.lists_refresh` → ожидание задания,
`lan.lists_state`, `lan.feed_put`), таблица `awg_lan` (`fw.gw_lan_table`), адреса интерфейсов (`iface.addrs_all`),
апстримы своего резолвера (`dns.upstreams`), привязка своего резолвера (`lan.resolver_bind`: юнит и слушатели :53). Что обвязка записала о
локальной сети при последнем применении (интерфейс, отказ раздела), модуль берёт из обхода `gw.host` того же такта.

Отказ службы хоста — `kernel.host.HostRefused` как есть: «не узнать» — не «таблицы нет» и не «списки пусты».
Исполнение — `core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.dns.model import Upstream
from awgbot.core.fw.model import GwLanTable
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job.model import JobHow
from awgbot.core.lan.model import FeedName, ListsState, ResolverBind
from awgbot.core.model import Ran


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

    def resolver(self) -> ResolverBind:
        """Привязка своего резолвера локальной сети (awg-gw-dns.service): состояние юнита, свои и чужие слушатели
        порта 53."""
        ...


__all__ = ["Host"]

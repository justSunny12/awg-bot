"""needs.py — что зона берёт у соседей (доли их договоров): сети Telegram, собственный адрес и keepalive, память
хоста, занятые на хосте порты, принятый снимок к действию `ZoneGuestPut(rep.bin)`."""
from __future__ import annotations

from typing import Callable, Iterable, Protocol

from awgbot.agent.channels.telegram.model import Networks, Pool
from awgbot.agent.resolver.model import Admin
from awgbot.agent.wire.pair.st import St


class Resolver(Protocol):
    def admin(self) -> Admin:
        """Резолвер администратора в туннеле (`resolver.admin`)."""


class Telegram(Protocol):
    def networks(self) -> Networks:
        """Сети Telegram: `core`, `learned` — откуда он доставляет, `out` — куда ходят сами (`channels.telegram`)."""

    def pool(self) -> Pool:
        """Состояние выученных адресов (`channels.telegram.pool`)."""


class Configs(Protocol):
    def own_host(self) -> str:
        """Собственный адрес сервера — сторонам зоны для шлюзов основы (`configs.own_host`)."""

    def keepalive(self) -> str:
        """Период поддержания связи пиров, как его печатает конфиг (`configs.keepalive`)."""


PeerSt = Callable[[], St | None]               # последнее `st` второй стороны (`session.peer_st`)
Memory = Callable[[], int | None]              # доступная память хоста, байт (`health.memory`); не узнать — `None`
Listening = Callable[[], Iterable[int]]        # порты, которые уже слушает хост (интерфейсы AWG, линки слотов)
Released = Callable[[], bytes | None]          # снимок, принятый словом `released`; нет — `None`
FwSync = Callable[[], None]                    # пересобрать таблицу файервола (`firewall.sync`)

__all__ = ["Configs", "FwSync", "Listening", "Memory", "PeerSt", "Released", "Resolver", "Telegram"]

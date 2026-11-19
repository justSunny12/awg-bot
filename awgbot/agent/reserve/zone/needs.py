"""needs.py — что зона берёт у соседей (доли их договоров) и узкие протоколы там, где у владельца нужной операции нет:
сети Telegram, собственный адрес и keepalive, память хоста, пересборка таблицы файервола, таблица РФ-доступа, порт
гостевого канала, принятый снимок к действию `ZoneGuestPut(rep.bin)`, замер запасного слота гостя."""
from __future__ import annotations

from typing import Callable, Protocol

from awgbot.agent.channels.telegram.model import Networks
from awgbot.agent.firewall.model import Synced
from awgbot.agent.routing.model import Mark, Monitor, Verdict
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Bytes, IfName, Port


class Telegram(Protocol):
    def networks(self) -> Networks:
        """Сети Telegram: `core`, `learned` — откуда он доставляет, `out` — куда ходят сами (`channels.telegram`)."""


class Configs(Protocol):
    def own_host(self) -> str:
        """Собственный адрес сервера — сторонам зоны для шлюзов основы (`configs.own_host`)."""

    def keepalive(self) -> str:
        """Период поддержания связи пиров, как его печатает конфиг (`configs.keepalive`)."""


class Health(Protocol):
    def memory(self) -> Bytes | None:
        """Доступная память хоста свежим замером (`health.memory`); не узнать — `None`."""


class Firewall(Protocol):
    def sync(self) -> Synced:
        """Пересобрать таблицу файервола по разделам (`firewall.sync`)."""


class Routing(Protocol):
    def table(self) -> int:
        """Таблица РФ-доступа (`app.routing.table`; таблицы запасных слотов — от неё + номер слота) — подсетям зоны
        на каждый вызов. Операции у `routing` нет: должна появиться чтением его договора."""


class Channel(Protocol):
    def channel_port(self) -> Port:
        """Порт гостевого канала зоны (`app.routing.link_channel_port`): его слушает гостевой экземпляр для шлюзов
        основы, хоть у этого сервера своих шлюзов нет. `slots.channel_ports().port` его не заменяет — без своих
        развёрнутых слотов он `None`; операция должна появиться у `slots`."""


class SpareRouting(Protocol):
    """Доля `routing.Api` гостевого экземпляра для запасного слота: замер и сроки автомата."""

    def probe_via(self, link: IfName, mark: Mark | None, standby: bool) -> Verdict:
        """Замер через таблицу запасного слота (`routing.probe_via`)."""

    def monitor(self) -> Monitor:
        """Числа автомата (`routing.monitor`): `standby_probe` — срок замера ждущего запасного."""


PeerSt = Callable[[], St | None]               # последнее `st` второй стороны (`session.peer_st`)
Released = Callable[[], bytes | None]          # снимок, принятый словом `released` и ждущий у приёма; нет — `None`

__all__ = ["Channel", "Configs", "Firewall", "Health", "PeerSt", "Released", "Routing", "SpareRouting", "Telegram"]

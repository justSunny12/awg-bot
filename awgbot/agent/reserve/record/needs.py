"""needs.py — что тело записи берёт у соседей (доли их договоров): адреса сервера у `configs`, последнее `st`
второй стороны у `session`, строку пары у `pair/store`, свои шлюзы и их каналы у `slots`."""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.slots.model import Channel, Slot, SlotId
from awgbot.agent.wire.pair.st import St


class Configs(Protocol):
    def server_host(self) -> Host:
        """Адрес сервера для пользователей (`app.network.server_host`) — имя записи; пусто — не задан."""

    def own_host(self) -> Host:
        """Собственный адрес сервера (`app.network.self_host`, иначе адрес для пользователей) — свой адрес."""


class Session(Protocol):
    def peer_st(self) -> St | None:
        """Последнее `st` второй стороны: её собственный адрес (`host`) и где она видит этот сервер (`you`)."""


class PairStore(Protocol):
    def peer(self) -> Peer | None:
        """Строка пары: собственный адрес второго сервера, как он его назвал при сопряжении (`host`)."""


class Slots(Protocol):
    def list(self) -> list[Slot]:
        """Свои слоты шлюзов."""

    def channel(self, slot: SlotId) -> Channel:
        """Канал слота: на связи ли шлюз (`online`) и по какому адресу он достучался до сервера (`srv_ep`)."""


__all__ = ["Configs", "PairStore", "Session", "Slots"]

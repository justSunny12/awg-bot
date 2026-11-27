"""_host — сторона хоста модуля peers: интерфейсы AWG у службы хоста (`iface.*`), юнит подъёма
интерфейса (`unit.iface_state`), заведение интерфейса окна переезда заданием.

Конфиг интерфейса сервера пишет только служба хоста и всегда целиком, из своей модели; агент текста
конфига не получает — ответы типами. Длинное чтение правки конфига (`conf_wait`) идёт отдельным
соединением клиента: у процесса один такой вызов за раз (его держит долгая задача `peers.watch`).
Отказ службы хоста — `kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом
службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.iface.model import ConfChange, ConfHead, ConfPeer, Defined, Params, Peer, PeerState
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState


class Host(Protocol):
    def show(self, iface: str) -> Sequence[PeerState]: ...

    def params(self, iface: str) -> Params: ...

    def psk(self) -> str: ...

    def conf_peers(self, iface: str) -> Sequence[ConfPeer]: ...

    def allowed(self, iface: str) -> Sequence[str]: ...

    def addrs(self, iface: str) -> Sequence[str]: ...

    def heads(self) -> Sequence[ConfHead]: ...

    def live_addrs(self, iface: str) -> Sequence[str]: ...

    def conf_wait(self, iface: str, seen: str | None, seconds: int) -> ConfChange:
        """Длинное чтение «жди правки конфига» — по отдельному соединению."""
        ...

    def addr_put(self, iface: str, cidr: str) -> bool: ...

    def addr_del(self, iface: str, cidr: str) -> bool: ...

    def peer_put(self, iface: str, peer: Peer) -> bool: ...

    def rebuild(self, iface: str, back: Sequence[Peer]) -> bool: ...

    def peer_del(self, iface: str, pub: str) -> bool: ...

    def restart(self, iface: str) -> None: ...

    def define(self, iface: str, subnet_prefix: str, port: int | None) -> tuple[Ran[JobHow], Defined | None]:
        """Завести интерфейс заданием и дождаться итога; удалось — и что создано (`define_result`)."""
        ...

    def retire(self, iface: str) -> bool: ...

    def iface_state(self, iface: str) -> UnitState: ...


__all__ = ["Host"]

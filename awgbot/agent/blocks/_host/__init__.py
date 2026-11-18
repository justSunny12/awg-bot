"""_host — сторона хоста модуля blocks: список адресов, закрытых в ядре.

Список — целиком, поколениями: служба хоста держит принятый список и его поколение, ставит его
одной операцией ядра и сама возвращает ядро к принятому, если они разошлись. Модуль читает
принятый (`image`), правит и отдаёт следующим поколением (`put`); поколение не новее принятого —
`Stale`: список сдвинул кто-то ещё, перечитать и повторить. Отказ службы хоста —
`kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом службы хоста (одно на все
роли: гостевому экземпляру подменяется служба хоста, а не сторона модуля).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from awgbot.proto.types import Addr4


class Stale(Exception):
    """Поколение не новее принятого: список успели сдвинуть между чтением и записью."""


@dataclass(frozen=True)
class Image:
    """Принятый список и его поколение (принятого нет — поколение 0, список пуст)."""
    gen: int
    addrs: frozenset[str]


class Host(Protocol):
    def image(self) -> Image:
        """Принятый список. Не прочитан — `HostRefused` (это «не узнать», а не «пусто»)."""
        ...

    def put(self, addrs: frozenset[str], gen: int) -> bool:
        """Отдать список поколением `gen`; ответ — изменился ли хост. Поколение не новее — `Stale`."""
        ...

    def live(self) -> frozenset[Addr4]:
        """Что стоит в ядре сейчас."""
        ...


__all__ = ["Host", "Image", "Stale"]

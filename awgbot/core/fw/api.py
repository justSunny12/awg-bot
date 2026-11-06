"""api.py — договор модуля fw: команды core о файерволе хоста."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.fw.model import DropImage
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Applied, Max

DROP_MAX = 4096                          # адресов в списке блокировок


class Api(Protocol):
    @act
    def drop_put(self, addrs: Annotated[tuple[Addr4, ...], Max(DROP_MAX)], gen: int) -> Applied:
        """Заблокированные адреса — список целиком: пакеты с этих адресов через
        хост не пересылаются. Тот же список — хост не трогается; поколение не
        новее принятого при другом списке — `stale`."""

    @read
    def drop_get(self) -> DropImage:
        """Принятый список и его поколение."""

    @read
    def drop_live(self) -> tuple[Addr4, ...]:
        """Что стоит в ядре сейчас (расхождение с принятым core чинит сам, тактом)."""

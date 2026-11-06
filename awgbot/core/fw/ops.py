"""ops.py — исполнение команд модуля fw: по объекту на ресурс."""
from __future__ import annotations

from typing import Final

from awgbot.core.desired import Desired
from awgbot.core.fw.drop import Drop
from awgbot.core.fw.model import DropImage
from awgbot.core.os.host import Host
from awgbot.proto.types import Addr4, Applied


class Fw:
    def __init__(self, host: Host, desired: Desired) -> None:
        self.drop: Final = Drop(host, desired)

    def drop_put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        return self.drop.put(addrs, gen)

    def drop_get(self) -> DropImage:
        return self.drop.get()

    def drop_live(self) -> tuple[Addr4, ...]:
        return self.drop.live()

    def restore(self) -> None:
        """Старт core: ограждающие ресурсы — из принятого состояния."""
        self.drop.restore()

    def settle(self) -> None:
        """После открытия сокета: что можно не успеть к первой команде."""
        self.drop.settle()

    def check(self) -> None:
        """Такт сверки ограждающих ресурсов."""
        self.drop.check()

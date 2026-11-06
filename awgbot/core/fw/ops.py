"""ops.py — исполнение команд модуля fw: по объекту на ресурс."""
from __future__ import annotations

from pathlib import Path
from typing import Final

from awgbot.core.desired import Desired
from awgbot.core.fw.drop import Drop
from awgbot.core.fw.host.guard import MAIN_CONF, RULES_FILE, Guard
from awgbot.core.fw.model import Counted, DropImage, HostPut, HostSpec, HostState, Relay, SetLive
from awgbot.core.os.host import Host
from awgbot.proto.types import Addr4, Applied


class Fw:
    def __init__(self, host: Host, desired: Desired, state: Path | None = None, *,
                 rules_file: str = RULES_FILE, main_conf: str = MAIN_CONF) -> None:
        self.drop: Final = Drop(host, desired)
        self.host: Final = Guard(host, desired, state if state is not None else desired.root.parent,
                                 rules_file=rules_file, main_conf=main_conf)

    def host_put(self, spec: HostSpec) -> HostPut:
        return self.host.put(spec)

    def host_try(self, spec: HostSpec, seconds: int) -> None:
        self.host.try_(spec, seconds)

    def host_try_end(self) -> bool:
        return self.host.try_end()

    def host_state(self) -> HostState:
        return self.host.state()

    def host_set(self, name: str) -> SetLive:
        return self.host.live(name)

    def host_counters(self, name: str) -> tuple[Counted, ...]:
        return self.host.counters(name)

    def host_relay(self) -> Relay:
        return self.host.relay()

    def drop_put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        return self.drop.put(addrs, gen)

    def drop_get(self) -> DropImage:
        return self.drop.get()

    def drop_live(self) -> tuple[Addr4, ...]:
        return self.drop.live()

    def restore(self) -> None:
        """Старт core: ограждающие ресурсы — из принятого состояния."""
        try:
            self.drop.restore()
        finally:
            self.host.restore()                          # оборванная проба файервола — к принятой таблице

    def settle(self) -> None:
        """После открытия сокета: что можно не успеть к первой команде."""
        self.drop.settle()

    def check(self) -> None:
        """Такт сверки ограждающих ресурсов."""
        try:
            self.drop.check()
        finally:
            self.host.check()

    def stop(self) -> None:
        self.host.stop()

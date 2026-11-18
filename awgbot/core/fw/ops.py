"""ops.py — исполнение операций модуля fw: по объекту на ресурс."""
from __future__ import annotations

from typing import Final

from awgbot.core.desired import Desired
from awgbot.core.fw.acct import Acct
from awgbot.core.fw.drop import Drop
from awgbot.core.fw.gw.local import GwLocalFile
from awgbot.core.fw.gw.tables import GwTables
from awgbot.core.fw.host.guard import Guard
from awgbot.core.fw.model import (AcctDevices, AcctImage, AcctLinks, AcctSubnets, Counted, DropImage, Forward,
                                  GwDynSet, GwLanTable, GwLocal, GwTable, HostPut, HostSet, HostSpec, HostState,
                                  NetAny, Relay, SetLive)
from awgbot.core.os.host import Host
from awgbot.proto.types import Addr4, Applied


class Fw:
    def __init__(self, host: Host, desired: Desired, *, mark: str | None, image_path: str, scale: float = 1.0) -> None:
        """`mark` — путь хоста отметки «шла проба» таблицы хоста (`None` — без отметки);
        `image_path` — путь образа принятой таблицы (для отказа чтения); `scale` — множитель
        сроков процесса."""
        self.drop: Final = Drop(host, desired)
        self.host: Final = Guard(host, desired, mark=mark, image_path=image_path, scale=scale)
        self._acct: Final = Acct(host)                             # учёт РФ-трафика: таблица счётчиков
        self._gw: Final = GwTables(host)                           # таблицы шлюза: чтения и наборы с динамикой
        self._local: Final = GwLocalFile(host)                     # локальные настройки файервола шлюза

    def drop_put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        return self.drop.put(addrs, gen)

    def drop_get(self) -> DropImage:
        return self.drop.get()

    def drop_live(self) -> tuple[Addr4, ...]:
        return self.drop.live()

    def host_put(self, spec: HostSpec) -> HostPut:
        return self.host.put(spec)

    def host_try(self, spec: HostSpec, seconds: int) -> None:
        self.host.try_(spec, seconds)

    def host_try_end(self) -> bool:
        return self.host.try_end()

    def host_state(self) -> HostState:
        return self.host.state()

    def host_set(self, name: HostSet) -> SetLive:
        return self.host.live(name)

    def host_counters(self, name: HostSet) -> tuple[Counted, ...]:
        return self.host.counters(name)

    def host_accepted(self) -> HostSpec | None:
        return self.host.accepted()

    def host_render(self, spec: HostSpec) -> str:
        return self.host.render(spec)

    def host_relay(self) -> Relay:
        return self.host.relay()

    def acct_get(self) -> AcctImage | None:
        return self._acct.get()

    def acct_put(self, links: AcctLinks, subnets: AcctSubnets, pair_peer4: Addr4 | None, devices: AcctDevices) -> bool:
        return self._acct.put(links, subnets, pair_peer4, devices)

    def gw_table(self) -> GwTable:
        return self._gw.table()

    def gw_lan_table(self) -> GwLanTable:
        return self._gw.lan_table()

    def gw_forward(self) -> Forward:
        return self._gw.forward()

    def gw_set_put(self, name: GwDynSet, elems: tuple[NetAny, ...]) -> bool:
        return self._gw.set_put(name, elems)

    def gw_local(self) -> GwLocal:
        return self._local.get()

    def gw_local_put(self, patch: GwLocal) -> bool:
        return self._local.put(patch)

    # ── шаги жизни процесса ──────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста: ограждающие ресурсы — из принятого состояния."""
        try:
            self.drop.restore()
        finally:
            self.host.restore()                          # оборванная проба файервола — к принятой таблице

    def check(self) -> None:
        """Такт сверки ограждающих ресурсов."""
        try:
            self.drop.check()
        finally:
            self.host.check()

    def stop(self) -> None:
        self.host.stop()

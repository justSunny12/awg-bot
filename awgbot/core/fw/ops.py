"""ops.py — исполнение команд модуля fw: по объекту на ресурс."""
from __future__ import annotations

from pathlib import Path
from typing import Final

from awgbot.core.desired import Desired
from awgbot.core.fw.acct import Acct
from awgbot.core.fw.drop import Drop
from awgbot.core.fw.gw.env import FW_ENV, GwEnv
from awgbot.core.fw.gw.tables import GwTables
from awgbot.core.fw.host.guard import MAIN_CONF, RULES_FILE, Guard
from awgbot.core.fw.legacy import LegacyGate
from awgbot.core.fw.model import (AcctDevices, AcctImage, AcctLinks, AcctSubnets, Counted, DropImage, EnvLine, Forward,
                                  GwLanTable, GwTable, HostPut, HostSpec, HostState, Relay, SetLive)
from awgbot.core.os.host import Host
from awgbot.proto.types import Addr4, Applied


class Fw:
    def __init__(self, host: Host, desired: Desired, state: Path | None = None, *,
                 rules_file: str = RULES_FILE, main_conf: str = MAIN_CONF, gw_env: str = FW_ENV) -> None:
        self.drop: Final = Drop(host, desired)
        self.host: Final = Guard(host, desired, state if state is not None else desired.root.parent,
                                 rules_file=rules_file, main_conf=main_conf)
        self._acct: Final = Acct(host)                             # учёт РФ-трафика: таблица счётчиков
        self._gw: Final = GwTables(host)                           # таблицы шлюза: чтения и наборы с динамикой
        self._env: Final = GwEnv(host, path=gw_env)                # локальное состояние файервола шлюза
        self._legacy_gate: Final = LegacyGate(host)                # прежние ворота SSH в iptables: только снять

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

    def gw_set_put(self, name: str, elems: tuple[str, ...]) -> bool:
        return self._gw.set_put(name, elems)

    def gw_env(self) -> tuple[EnvLine, ...]:
        return self._env.get()

    def gw_env_put(self, lines: tuple[EnvLine, ...]) -> bool:
        return self._env.put(lines)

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

    # ── прежняя обвязка ──────────────────────────────────────────────────────
    def legacy_gate_drop(self) -> bool:
        return self._legacy_gate.drop()

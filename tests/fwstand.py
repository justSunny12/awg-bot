"""Стенд модуля файервола агента: пустая база ядра с таблицами состояния, часы
под рукой теста, подставные служба хоста, настройки, факты сборки и хост.

Служба хоста ведёт себя по своему договору: принятая таблица и пробная на срок;
постановка другой таблицы снимает идущую пробу и говорит об этом; та же —
хост не трогает; срок идёт по часам стенда. Отказ следующего вызова задаётся
именем операции. Настройки зовут наблюдателя после записи — так подставляется
постановка «в соседнем потоке» в окне подтверждения.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Sequence

from awgbot.agent.firewall.ops import Conf, Firewall, Ports, Refused
from awgbot.agent.firewall.spec.sources import Facts
from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.core.fw.model import HostPut, HostSpec, HostState, SetLive

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)


class Core:
    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self.accepted: HostSpec | None = None
        self.trying: HostSpec | None = None
        self.until: datetime | None = None
        self.refuse: dict[str, Refused] = {}           # операция → отказ её следующего вызова
        self.calls: list[str] = []
        # возврат принятой по сроку не встаёт: пробная остаётся в ядре, служба хоста говорит «срок вышел,
        # принятая не вернулась» (`try_over`), пока её не снимут (`host_try_end`, постановка) или тест не
        # сбросит признак (такт службы хоста вернул принятую)
        self.stuck = False

    def _gate(self, op: str) -> None:
        self.calls.append(op)
        if op in self.refuse:
            raise self.refuse.pop(op)

    def _left(self) -> int:
        if self.until is None:
            return 0
        left = int((self.until - self._now()).total_seconds())
        if left <= 0:
            if not self.stuck:
                self.trying, self.until = None, None   # срок вышел — служба хоста вернула принятую сама
            return 0
        return left

    def _over(self) -> bool:
        return self._left() <= 0 and self.until is not None

    def host_put(self, spec: HostSpec) -> HostPut:
        self._gate("host_put")
        over = self._over()
        if spec == self.accepted and not over:
            return HostPut(changed=False, try_ended=False)
        ended = self._left() > 0 or over
        self.accepted, self.trying, self.until = spec, None, None
        return HostPut(changed=True, try_ended=ended)

    def host_try(self, spec: HostSpec, seconds: int) -> None:
        self._gate("host_try")
        if self.accepted is None:
            raise Refused("invalid", "no_accepted")
        if self._left() <= 0:                          # срок прежней вышел: сначала принятая, срок — свой
            self.until = self._now() + timedelta(seconds=seconds)
        self.trying = spec

    def host_try_end(self) -> bool:
        self._gate("host_try_end")
        was = self._left() > 0 or self._over()
        self.trying, self.until = None, None
        return was

    def host_state(self) -> HostState:
        self._gate("host_state")
        return HostState(table=self.accepted is not None, accepted=self.accepted is not None, in_file=True,
                         nat=True, try_left=self._left(), try_over=self._over())

    def host_set(self, name: str) -> SetLive:
        """Набор устройств администратора — из того, что стоит в ядре; другие наборы стенду не нужны."""
        self._gate("host_set")
        spec = self.live()
        if spec is None or name != "admin4":
            return SetLive(present=False)
        return SetLive(present=True, elems=tuple(spec.tunnel_admin4))

    def live(self) -> HostSpec | None:
        """Что стоит в ядре сейчас: пробная, пока идёт её срок (или пока не встал возврат), иначе принятая."""
        return self.trying if self._left() > 0 or self._over() else self.accepted


class Settings:
    def __init__(self) -> None:
        self.list: list[str] = []
        self.on = False
        self.tcp: list[int] = []                       # прочие открытые порты
        self.udp: list[int] = []
        self.watch: Callable[[], None] | None = None   # наблюдатель настроек: зовётся после каждой записи
        self.puts: list[dict] = []

    def allow(self) -> list[str]:
        return list(self.list)

    def enabled(self) -> bool:
        return self.on

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None,
            open_tcp: Sequence[int] | None = None, open_udp: Sequence[int] | None = None) -> None:
        rec: dict = {"allow": None if allow is None else list(allow), "enabled": enabled}
        if open_tcp is not None or open_udp is not None:
            rec.update(open_tcp=None if open_tcp is None else list(open_tcp),
                       open_udp=None if open_udp is None else list(open_udp))
            self.tcp = list(open_tcp) if open_tcp is not None else self.tcp
            self.udp = list(open_udp) if open_udp is not None else self.udp
        self.puts.append(rec)
        if allow is not None:
            self.list = list(allow)
        if enabled is not None:
            self.on = bool(enabled)
        if self.watch is not None:
            self.watch()


class Src:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.admin: list[str] = ["10.8.1.2"]
        self.awg_ports: list[int] = [51820]            # состав сети: смена — другая таблица при любом фильтре
        self.zone_link_ports: list[int] = []

    def facts(self) -> Facts:
        return Facts(ssh_port=2222, allow=tuple(self._settings.list), enabled=self._settings.on,
                     open_tcp=tuple(self._settings.tcp), open_udp=tuple(self._settings.udp),
                     tunnel_nets4=("10.8.1.0/24",), tunnel_ifs=("awg0",), awg_ports=tuple(self.awg_ports),
                     zone_link_ports=tuple(self.zone_link_ports), link_ifs=(), link_peers4=(), channel_port=0,
                     wan_ifs=("eth0",))

    def admin_addrs(self):
        return list(self.admin)

    def transit_links(self):
        return []

    def channel_extra(self):
        return []

    def held_hosts(self):
        return {}


class Host:
    def __init__(self) -> None:
        self.gate_left = True                          # прежние ворота ещё стоят
        self.gate_refuse = ""

    def table(self, spec: HostSpec) -> str:
        return f"table filter={spec.filter} allow4={list(spec.ssh_allow4)}"

    def in_file(self, spec: HostSpec) -> bool:
        return True

    def ufw(self) -> bool:
        return False

    def firewalld(self) -> bool:
        return False

    def gate_retire(self) -> bool:
        if self.gate_refuse:
            raise Refused("busy", "", self.gate_refuse)
        was, self.gate_left = self.gate_left, False
        return was


class Stand:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.actor: str | None = "cli:root"
        self.clock = Clock(now=lambda: self.at)
        self.core = Core(lambda: self.at)
        self.settings = Settings()
        self.src = Src(self.settings)
        self.host = Host()
        self.conf = Conf(trial_seconds=180)
        self.fw = self.module(self.kernel)

    def module(self, kernel: Kernel) -> Firewall:
        """Ещё один экземпляр модуля над теми же портами (перезапуск процесса, второй процесс)."""
        return Firewall(kernel, clock=self.clock, actor=lambda: self.actor,
                        ports=Ports(core=self.core, sources=self.src, settings=self.settings, host=self.host,
                                    conf=lambda: self.conf, resolve=lambda name: []))

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def plant(self, key: str, value: str) -> None:
        with self.kernel.tx():
            state.put(self.kernel.conn(), key, value)

    def close(self) -> None:
        self.kernel.close()

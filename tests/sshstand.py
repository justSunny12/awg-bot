"""Стенд модуля порта входа агента: пустая база ядра с таблицами состояния и
служб, подставные sshd хоста, настройка порта и фильтр входа.

Каждый порт пишет свои вызовы в общий журнал `calls` — по нему тесты видят
порядок («настройка → sshd → настройка назад»). Отказ службы хоста задаётся
текстом: `None` — порт отвечает.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.sshaccess.model import SshdOwner
from awgbot.agent.sshaccess.ops import Allowed, Ports, Refused, SshAccess
from awgbot.proto.types import Port

NO_OWNER = SshdOwner(kind="", where="", port=None, detail="", files=[])
GENERATOR = SshdOwner(kind="generator", where="", port=None, detail="DUMMY managed: do not edit",
                      files=["/etc/ssh/sshd_config"])
OMV = SshdOwner(kind="omv", where="DUMMY-where", port=Port(22), detail="", files=["/etc/ssh/sshd_config"])


class Sshd:
    def __init__(self, calls: list[tuple[object, ...]], settings: "Settings") -> None:
        self.calls = calls
        self.settings = settings
        self.ports: list[int] = [22]
        self.who = NO_OWNER
        self.busy = ""
        self.down: dict[str, str] = {}             # операция → текст отказа службы хоста
        self.put_fail = ""

    def _refuse(self, what: str) -> None:
        if what in self.down:
            raise Refused(self.down[what])

    def listening(self) -> list[Port]:
        self._refuse("listening")
        return [Port(p) for p in self.ports]

    def owner(self) -> SshdOwner:
        self.calls.append(("owner",))
        self._refuse("owner")
        return self.who

    def port_busy(self, port: Port) -> str:
        self.calls.append(("busy", port))
        self._refuse("busy")
        return self.busy

    def port_put(self, port: Port) -> None:
        # что стоит в настройке в миг перезапуска sshd — по ней таблица уже открыла порт
        self.calls.append(("sshd", port, self.settings.port))
        if self.put_fail:
            raise Refused(self.put_fail)
        self.ports = [port]


class Settings:
    def __init__(self, calls: list[tuple[object, ...]]) -> None:
        self.calls = calls
        self.port = 22

    def ssh_port(self) -> Port:
        return Port(self.port)

    def ssh_port_put(self, port: Port) -> None:
        self.calls.append(("conf", port))
        self.port = int(port)


class Filter:
    def __init__(self) -> None:
        self.on = False
        self.got = Allowed()
        self.asked = 0

    def enabled(self) -> bool:
        return self.on

    def allowed(self) -> Allowed:
        self.asked += 1
        return self.got


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())        # журнал действий и исходы — для провода
        self.calls: list[tuple[object, ...]] = []
        self.settings = Settings(self.calls)
        self.sshd = Sshd(self.calls, self.settings)
        self.filter = Filter()
        self.ssh = SshAccess(self.kernel, ports=Ports(sshd=self.sshd, settings=self.settings, filter=self.filter))

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def close(self) -> None:
        self.kernel.close()

"""Роль стенда экранов в своём процессе: подъём по заданию запуска и операции мира над ней.

Подъём — та же сборка, что у роли в процессе тестов (`agent.lift`), над тем, что процессу роли даёт мир: служба
хоста — настоящим клиентом по сокету мира (`hostsock`), часы — файлом мира (`RoleClock`), канал линка — каталогом
сокетов (`LinkDir`). То, что знает только мир, роль зовёт обратными портами: выпуск кодов (`code` — счёт мира, поэтому
перезапуск его продолжает), набор номера модели хоста шлюза (`dial`), сетевые порты сборок (`net`) и файлы адресов
линка, которые роль начала слушать (`listened`): процесс, убитый сигналом, свой файл не снимет — снимает мир.

Слушатель сокета агента — в своём цикле событий в отдельном потоке: главный поток процесса исполняет вызовы мира по
одному и ждёт их синхронно.
"""
from __future__ import annotations

import functools
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pytest

from awgbot.agent.gw.channel import build as gwchannel_build
from awgbot.agent.gw.join import build as gwjoin_build
from awgbot.agent.gw.mon import build as mon_build
from awgbot.agent.gw.upd import build as gwupd_build
from awgbot.agent.health import build as health_build
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.slots import build as slots_build
from awgbot.agent.slots.channel import transport as srv_transport
from awgbot.agent.gw.channel import transport as gw_transport

from . import proc_child
from .agent import Body, down, lift
from .clockfile import RoleClock
from .link import LinkDir
from .loop import Loop
from .proc_child import Job

PAUSE_CAP_S = 0.05                   # потолок паузы канала и обновления шлюза: срок стенда вместо 5 с ±40 %


@dataclass(frozen=True)
class Names:
    """Порт `names` сборки слотов: имя сервера — имя роли стенда; сети у стенда нет — разрешение имени не
    отвечает (`OSError`), как DNS, который не ответил."""
    host: str

    def resolve(self, name: str) -> list[str]:
        raise OSError(f"{name}: сети у стенда нет")

    def hostname(self) -> str:
        return self.host


def _through(monkeypatch: pytest.MonkeyPatch, module: Any, **swap: Any) -> None:
    """Сборка модуля с портами стенда `swap` вместо названных ролью (и вместо подменённых стендом ролей)."""
    real = module.build

    def build(*args: Any, **kw: Any) -> Any:
        kw.update(swap)
        return real(*args, **kw)
    monkeypatch.setattr(module, "build", build)


def _pause(event: threading.Event, timeout_s: float) -> bool:
    """Пауза с потолком стенда: событие будит сразу, как у настоящей паузы."""
    return event.wait(min(timeout_s, PAUSE_CAP_S))


class Links:
    """Каталог сокетов линка у роли: слушатель, который роль открыла, мир узнаёт сразу — путь и inode файла."""

    def __init__(self, path: str) -> None:
        self.dir = LinkDir(Path(path))

    def listen(self, addr: str, port: int) -> srv_transport.Listener:
        got = self.dir.listen(addr, port)
        where = self.dir._file(addr, port)          # noqa: SLF001 — имя файла адреса знает только каталог линка
        proc_child.port("listened")(str(where), os.stat(where).st_ino)
        return got

    def connect(self, addr: str, port: int, timeout_s: float) -> gw_transport.Conn:
        return self.dir.connect(addr, port, timeout_s)


class _Net:
    """Сетевой порт сборки `name` у мира: каждый метод — вызов обратным портом `net`."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Callable[..., Any]:
        if attr.startswith("_"):
            raise AttributeError(attr)
        return functools.partial(proc_child.port("net"), self._name, attr)


class Role:
    """Роль процесса: поднимается командой мира `up`, останавливается его `down` (`proc_child.DOWNS`)."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self.links = Links(job.link_dir)
        self.body: Body | None = None
        self._host: HostClient | None = None
        self._loop: Loop | None = None
        self._terms: dict[int, Any] = {}

    def up(self) -> None:
        job = self.job
        assert job.role is not None and self.body is None, "роль процесса поднимается один раз"
        mp = pytest.MonkeyPatch()            # не откатывается: подмены живут, пока жив процесс роли
        _through(mp, slots_build, transport=self.links, names=Names(job.name))
        _through(mp, gwchannel_build, transport=self.links, wait=_pause)
        _through(mp, gwupd_build, wait=_pause)
        mp.setattr(health_build, "build", functools.partial(health_build.build, hostname=lambda: job.name))
        # имя хоста в приветствии сопряжения — имя роли стенда, а не машины, где идёт прогон
        _through(mp, gwjoin_build, hostname=lambda: job.name)
        clock = RoleClock(job.clock_file)
        if "dial" in job.ports:
            # срок пробы выхода наружу в простое — по часам мира и без случайного сдвига: счёт работы роли за
            # шаги мира (расход в покое) не зависит от того, сколько настоящего времени шёл тест
            mp.setattr(mon_build, "build", functools.partial(mon_build.build, dial=proc_child.port("dial"),
                                                             hostname=lambda: job.name, monotonic=clock.monotonic,
                                                             spread=lambda base: base))
        self._host = HostClient.connect(job.host_sock)
        self._loop = Loop(f"agent-{job.name}")
        nets = {name: _Net(name) for name in job.nets}
        self.body = self._loop.run(lift(Path(job.tmp), mp, job.sockdir, role=job.role, host=self._host,
                                        clock=clock, nets=nets or None, zone=job.zone,
                                        unmodeled=job.unmodeled, codes=proc_child.port("code"),
                                        reopen=job.reopen))

    def down(self) -> None:
        """Как у входа процесса: долгие задачи, слушатель и база, затем клиент службы хоста и цикл."""
        try:
            if self.body is not None and self._loop is not None:
                self.body.halt()
                self._loop.run(down(self.body))
        finally:
            if self._host is not None:
                self._host.close()
            if self._loop is not None:
                self._loop.close()

    def _body(self) -> Body:
        assert self.body is not None, "роль процесса ещё не поднята"
        return self.body

    def api(self, module: str, name: str, args: tuple[Any, ...], kw: dict[str, Any]) -> Any:
        return getattr(self._body().api(module), name)(*args, **kw)

    def terminal(self) -> int:
        """Новый терминал хоста (своя команда — свой ключ вызовов); ответ — его номер для `term`."""
        n = len(self._terms) + 1
        self._terms[n] = self._body().terminal()
        return n

    def term(self, n: int, name: str, args: tuple[Any, ...], kw: dict[str, Any]) -> Any:
        return getattr(self._terms[n], name)(*args, **kw)

    def commands(self) -> dict[str, Callable[..., Any]]:
        return {"up": self.up, "api": self.api, "tick": lambda job: self._body().tick(job),
                "tasks_start": lambda names: self._body().start(tuple(names)),
                "tasks_halt": lambda: self._body().halt(), "terminal": self.terminal, "term": self.term,
                "acts": lambda: self._body().acts(), "commits": lambda: self._body().commits()}


_role: Role | None = None


def current() -> Role:
    """Роль этого процесса — для функций, которые мир исполняет в нём (`run`)."""
    assert _role is not None, "процесс без роли"
    return _role


def commands(job: Job) -> dict[str, Callable[..., Any]]:
    """Команды роли для канала управления; остановка роли — до ответа на `down`."""
    global _role
    _role = Role(job)
    proc_child.DOWNS.append(_role.down)
    return _role.commands()


__all__ = ["Links", "Names", "PAUSE_CAP_S", "Role", "commands", "current"]

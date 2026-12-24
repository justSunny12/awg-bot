"""Как тесты входа процесса поднимают агента: настройки процесса во временных каталогах и журнал шагов входа.

Журнал (`Journal`) записывает, что вход сделал и в каком порядке, — подменой мест, которые вход зовёт по имени:
шаги старта (`kernel.starts.run`: группа и каждый шаг), замечания, слушатель (`start`, `close`), планировщик (`start`,
`stop`), начатые обновления адаптера (`Seat.drain`), клиент службы хоста (`close`) и база (`Kernel.close`). Такты
модулей записываются первым ходом и сами не исполняются: тест видит, когда планировщик их позвал, а такт не ходит
ни в сеть, ни к службе хоста. Долгие задачи, кроме наблюдателя настроек, ждут остановки и ничего не делают.
"""
from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import pytest

from awgbot.agent import main, serve as agent_serve
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.sched import Job, Task
from awgbot.agent.kernel.schedrun import Scheduler
from tests5.roles._make import LIMIT_S, Down

WATCH = "settings.watch"


def conf_of(tmp_path: Path, sockdir: str, role: str, *, bot_uid: int | None = None) -> main.Settings:
    data, etc = tmp_path / "data", tmp_path / "etc"
    for d in (data, etc / "agent"):
        d.mkdir(parents=True, exist_ok=True)
    return main.Settings(role=role, sock=os.path.join(sockdir, "run", "agent.sock"),  # type: ignore[arg-type]
                         core_sock=os.path.join(sockdir, "core.sock"), data=data, etc=etc, bot_uid=bot_uid,
                         sock_gid=None)


async def until(fact: Callable[[], bool], what: str = "факт") -> None:
    for _ in range(int(LIMIT_S / 0.01)):
        if fact():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{what} не наступил")


def watchers_alive() -> list[threading.Thread]:
    """Живые потоки наблюдателя файлов: исполнитель и читатели каталогов. Поток `InotifyFD` (Linux) не в счёт: он
    один на процесс, общий всем наблюдателям, и библиотека его не останавливает — слежение снимает читатель каталога."""
    return [t for t in threading.enumerate()
            if type(t).__module__.startswith("watchdog") and type(t).__name__ != "InotifyFD" and t.is_alive()]


class Journal:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, jobs_run: bool = False) -> None:
        self.lines: list[tuple[str, str]] = []
        self._lock = threading.Lock()
        real_run, real_remarks = starts.run, starts.remarks

        def run(modules: Any, *, after_listen: bool) -> frozenset[str]:
            self.note("starts", "after_listen" if after_listen else "before_listen")
            return real_run([replace(m, starts=tuple(replace(s, run=self._step(s.name, s.run)) for s in m.starts))
                      for m in modules], after_listen=after_listen)
        monkeypatch.setattr(starts, "run", run)

        def remarks(modules: Any, events: Any) -> int:
            self.note("remarks", "")
            return real_remarks(modules, events)
        monkeypatch.setattr(starts, "remarks", remarks)

        real_listener = agent_serve.listener

        def listener(*args: Any, **kw: Any) -> Any:
            server = real_listener(*args, **kw)
            started, closed = server.start, server.close

            async def start() -> None:
                await started()
                self.note("listener", "start")

            async def close(*a: Any, **kw: Any) -> None:
                self.note("listener", "close")
                await closed(*a, **kw)
            server.start, server.close = start, close
            return server
        monkeypatch.setattr(agent_serve, "listener", listener)

        for cls, name in ((Scheduler, "start"), (Scheduler, "stop"), (agent_serve.Seat, "drain"), (Kernel, "close")):
            self._mark(monkeypatch, cls, name)

        real_add, real_tasks = Scheduler.add_all, Scheduler.tasks

        def add_all(sched: Scheduler, jobs: Any) -> None:
            real_add(sched, [j if jobs_run and not j.network else replace(j, run=self._job(j)) for j in jobs])
        monkeypatch.setattr(Scheduler, "add_all", add_all)

        def tasks(sched: Scheduler, found: Any) -> None:
            real_tasks(sched, [t if t.name == WATCH else Task(t.name, lambda stop: stop.wait(), t.roles)
                               for t in found])
        monkeypatch.setattr(Scheduler, "tasks", tasks)

    def note(self, what: str, name: str) -> None:
        with self._lock:
            self.lines.append((what, name))

    def _step(self, name: str, fn: Callable[[], None]) -> Callable[[], None]:
        def step() -> None:
            self.note("step", name)
            fn()
        return step

    def _job(self, job: Job) -> Callable[[], None]:
        def run() -> None:
            self.note("job", job.name)
        return run

    def _mark(self, monkeypatch: pytest.MonkeyPatch, cls: type, name: str) -> None:
        real = getattr(cls, name)
        label = f"{cls.__name__}.{name}"
        if asyncio.iscoroutinefunction(real):
            async def marked_async(this: Any, *a: Any, **kw: Any) -> Any:
                self.note("stop", label)
                return await real(this, *a, **kw)
            monkeypatch.setattr(cls, name, marked_async)
        else:
            def marked(this: Any, *a: Any, **kw: Any) -> Any:
                self.note("stop" if name != "start" else "sched", label)
                return real(this, *a, **kw)
            monkeypatch.setattr(cls, name, marked)

    def index(self, what: str, name: str) -> int:
        with self._lock:
            return self.lines.index((what, name))

    def has(self, what: str, name: str) -> bool:
        with self._lock:
            return (what, name) in self.lines

    def stops(self) -> list[str]:
        with self._lock:
            return [n if w == "stop" else w for w, n in self.lines if w == "stop" or (w, n) == ("listener", "close")]


def down_host(journal: Journal) -> HostClient:
    """Клиент службы хоста, у которого сокет лежит; его закрытие пишется в журнал."""
    return HostClient(lambda module, api, waiting: Down(module), lambda: journal.note("stop", "HostClient.close"))


def host_reached(monkeypatch: pytest.MonkeyPatch, journal: Journal) -> None:
    """Служба хоста отвечает на привет сразу; клиент к ней — `down_host`."""
    monkeypatch.setattr(main, "_greet", lambda path: None)
    monkeypatch.setattr(main.HostClient, "connect", staticmethod(lambda path, **kw: down_host(journal)))


def exit_held(monkeypatch: pytest.MonkeyPatch) -> None:
    """`main.main` под тестом: выход, бросивший потоки (`os._exit`), убил бы исполнитель тестов — вместо него
    провал теста; предел ожидания своих потоков — короткий."""
    def hard(rc: int) -> None:
        raise AssertionError(f"выход процесса бросил свои потоки (код {rc})")
    monkeypatch.setattr(main.os, "_exit", hard)
    monkeypatch.setattr(main, "EXIT_WORK_S", 2.0)


__all__ = ["Journal", "WATCH", "conf_of", "down_host", "exit_held", "host_reached", "until", "watchers_alive"]

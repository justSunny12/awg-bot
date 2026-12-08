"""Роль стенда экранов в своём процессе — лицо агента у мира.

    remote = await launch(tmp_path, sockdir, role="gateway", name=HOST, clock=clock, links=linkdir)
    remote.api("gw.channel").state()           # операция в процессе роли, ответ — тот же тип данных
    remote = await remote.restart("1.3.0")     # служба хоста перезапустила роль на другом выпуске
    await remote.down()

Лицо — то же, что у роли в процессе тестов (`agent.Agent`): `api`, `model`, `host`, `path`, `clock`, `unanswered`,
`tick`, `tasks`, `terminal`, `acts`. Модель хоста, подставная служба хоста и её журнал пробелов остаются у мира
(`HostSide`): роль ходит к ним настоящим клиентом службы хоста по сокету. Служба хоста переживает перезапуск агента,
поэтому её журнал пробелов — один на все процессы роли: пробелы прежнего процесса остаются в `unanswered`, шаги старта
нового — нет (их непрошедшие сверяет подъём перечнем `unmodeled`).

Синхронные вызовы роли (`api`, `tick`, `terminal`, `acts`) ждут ответа в том потоке, который их позвал: такт, который
спрашивает бота роли, мир зовёт из потока, как и в процессе тестов. Подъём, перезапуск и остановка — сопрограммы:
процесс роли поднимается и останавливается, пока цикл процесса тестов свободен (там живут боты).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, cast

from awgbot.agent.gw.join import api as join_api
from awgbot.agent.identity.model import Purpose
from awgbot.agent.kernel.wiring import Role

from . import hostsock
from .agent import LINE, STOP_S, VERSION, ZONE, Codes, _missing
from .clockfile import WorldClock
from .host import ServerHost
from .host_gw import GatewayHost
from .loop import Loop
from .proc import RoleProc
from .proc_child import Job


# шаги старта роли сервера, которые не проходят у роли в своём процессе: служба хоста за сокетом на операцию без
# ответа модели отказывает `internal`, как в работе, и сверка пиров и вставка резолвера отказ службы хоста переживают;
# в процессе тестов подставная служба бросает `Unprogrammed` — не отказ службы, и шаг не проходит (`STARTS_UNMODELED`)
SERVER_STARTS = frozenset({"resolver.admin"})


def _level() -> int:
    """Уровень корня журнала процесса тестов сейчас: роль пишет то, что увидел бы тест (`caplog.set_level`)."""
    return logging.getLogger().getEffectiveLevel()


class HostSide:
    """Служба хоста роли у мира: модель, её подставная служба с журналом пробелов и слушатель службы хоста — в своём
    цикле событий (`loop.Loop`), а не в цикле процесса тестов."""

    def __init__(self, model: Any, path: str, role: Role) -> None:
        self.model = model
        self.fake = model.fake()
        self.missed = _missing(self.fake)
        self.path = path
        self._loop = Loop(f"core-{os.path.basename(os.path.dirname(path))}")
        self._server = hostsock.serve(self.fake, path, role)
        try:
            self._loop.run(self._server.start())
        except BaseException:
            self._loop.close()
            raise

    def close(self) -> None:
        try:
            self._loop.run(self._server.close())
        finally:
            self._loop.close()


class _Calls:
    """Исполнитель модуля (или терминал) роли за границей процесса: каждый метод — операция `op` в процессе роли."""

    def __init__(self, proc: RoleProc, op: str, key: Any) -> None:
        self._proc = proc
        self._op = op
        self._key = key

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kw: Any) -> Any:
            return self._proc.call(self._op, self._key, name, args, kw)
        return call


class RemoteAgent:
    """Роль в своём процессе. Ответ `restart` — новый процесс той же роли; прежнее лицо больше не отвечает."""

    def __init__(self, job: Job, side: HostSide, clock: WorldClock, codes: Callable[[Purpose], str],
                 nets: Mapping[str, Any], before: list[str] | None = None) -> None:
        self.job = job
        self.side = side
        self.clock = clock
        self.nets = dict(nets)
        self.path = os.path.join(job.sockdir, "agent.sock")
        self.before = list(before or [])      # операции без ответа у прежних процессов роли
        self.mark = len(side.missed)          # с какой строки журнала пробелов — этот процесс после старта
        self.stopped = False
        self._codes = codes
        self._listened: dict[str, int] = {}   # файлы адресов линка, которые этот процесс начал слушать: inode
        ports: dict[str, Callable[..., Any]] = {"code": codes, "listened": self._listen}
        if "dial" in job.ports:
            ports["dial"] = side.model.dial
        if "net" in job.ports:
            ports["net"] = self._net
        self.proc = RoleProc(job, ports)

    @property
    def host(self) -> Any:
        return self.side.fake

    @property
    def model(self) -> Any:
        return self.side.model

    def api(self, module: str) -> Any:
        """Исполнитель модуля в процессе роли — для операций `@internal`; ответ и отказ — те же, что в процессе."""
        return _Calls(self.proc, "api", module)

    def tick(self, job: str) -> Any:
        return self.proc.call("tick", job)

    @contextlib.contextmanager
    def tasks(self, names: tuple[str, ...]) -> Iterator[list[str]]:
        """Долгие задачи `names` в процессе роли до выхода из блока; не остановилась за `STOP_S` — провал."""
        found: list[str] = self.proc.call("tasks_start", tuple(names))
        try:
            yield found
        finally:
            alive = self.proc.call("tasks_halt")
            assert not alive, f"долгие задачи не остановились за {STOP_S} с: {alive}"

    def terminal(self) -> join_api.Api:
        return cast(join_api.Api, _Calls(self.proc, "term", self.proc.call("terminal")))

    def acts(self) -> list[tuple[str, str, str]]:
        got: list[tuple[str, str, str]] = self.proc.call("acts")
        return got

    def commits(self) -> int:
        got: int = self.proc.call("commits")
        return got

    def unanswered(self) -> list[str]:
        """Операции службы хоста без ответа модели после подъёма роли — и у прежних её процессов."""
        return list(dict.fromkeys(self.before + self.side.missed[self.mark:]))

    def kill(self) -> None:
        """Процесс роли убит сигналом: файлы адресов линка он не снял — их снимает следующий `restart` или `down`."""
        self.proc.kill()

    async def restart(self, version: str | Callable[[], str] | None = None, *, line: str | None = None,
                      stopped: Callable[[], None] | None = None) -> RemoteAgent:
        """Служба хоста перезапустила роль: прежний процесс остановлен (или убит), новый — на выпуске `version`
        (`None` — прежний; функция — выпуск, который стоит на хосте, когда роли нет: её спрашивают после
        `stopped`) над той же базой, службой хоста, часами и выпуском кодов. `stopped` — что случилось на хосте,
        пока роли не было."""
        assert not self.stopped, "роль уже остановлена: перезапускать нечего"
        await asyncio.to_thread(self._halt)
        if stopped is not None:
            stopped()
        found = version() if callable(version) else version
        job = dataclasses.replace(self.job, version=found or self.job.version, line=line or self.job.line,
                                  reopen=True, log_level=_level())
        fresh = RemoteAgent(job, self.side, self.clock, self._codes, self.nets, before=self.unanswered())
        await fresh._up()
        return fresh

    async def down(self) -> None:
        """Остановить процесс роли и службу хоста. Роль, которую сменил `restart`, и вторая остановка — ничего."""
        if self.stopped:
            return
        try:
            await asyncio.to_thread(self._halt)
        finally:
            self.side.close()

    async def _up(self) -> None:
        try:
            await asyncio.to_thread(self.proc.call, "up")
        except BaseException:
            with contextlib.suppress(Exception):          # провал подъёма важнее провала остановки после него
                await asyncio.to_thread(self._halt)
            raise
        self.mark = len(self.side.missed)

    def _halt(self) -> None:
        self.stopped = True
        try:
            self.proc.stop()
        finally:
            self._unlink()

    def _unlink(self) -> None:
        """Файлы адресов линка, которые слушал прежний процесс и не снял сам (убит): мир знает, что он мёртв.
        Файл, который с тех пор занял другой слушатель (другой inode), не трогается."""
        for path, ino in self._listened.items():
            with contextlib.suppress(FileNotFoundError):
                if os.stat(path).st_ino == ino:
                    os.unlink(path)
        self._listened.clear()

    def _listen(self, path: str, ino: int) -> None:
        self._listened[path] = ino

    def _net(self, name: str, attr: str, *args: Any, **kw: Any) -> Any:
        return getattr(self.nets[name], attr)(*args, **kw)


async def launch(tmp_path: str | Path, sockdir: str, *, role: Role, name: str, clock: WorldClock,
                 links: str | Path, model: Any = None, nets: Mapping[str, Any] | None = None, zone: str = ZONE,
                 unmodeled: frozenset[str] | None = None, codes: Callable[[Purpose], str] | None = None,
                 version: str = VERSION, line: str = LINE) -> RemoteAgent:
    """Роль `role` в своём процессе на выпуске `version`: каталог роли `tmp_path`, сокеты агента и службы хоста —
    в `sockdir`, имя хоста — `name`, часы — файл мира, канал линка — каталог `links`. `model` — модель хоста (`None`
    — модель роли по умолчанию), `nets` — сетевые порты сборок по имени модуля, `unmodeled` — шаги старта, которые
    модель хоста не отвечает (`None` — `SERVER_STARTS` у сервера, пустой у шлюза), `codes` — выпуск кодов."""
    found = model if model is not None else (ServerHost() if role == "server" else GatewayHost())
    if found.moment is None:
        found.moment = clock.moment
    skipped = unmodeled if unmodeled is not None else (SERVER_STARTS if role == "server" else frozenset())
    side = HostSide(found, os.path.join(sockdir, "core.sock"), role)
    ports = ("code", "listened") + (("dial",) if role == "gateway" else ()) + (("net",) if nets else ())
    job = Job(version=version, line=line, name=name, role=role, tmp=str(tmp_path), sockdir=sockdir,
              host_sock=side.path, link_dir=str(links), clock_file=str(clock.path), zone=zone, unmodeled=skipped,
              ports=ports, log_level=_level(), nets=tuple(nets or ()))
    try:
        remote = RemoteAgent(job, side, clock, codes if codes is not None else Codes(), nets or {})
        await remote._up()
    except BaseException:
        side.close()
        raise
    return remote


__all__ = ["HostSide", "RemoteAgent", "SERVER_STARTS", "launch"]

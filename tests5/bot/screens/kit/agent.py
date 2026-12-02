"""Агент стенда экранов: собранная роль над временной базой, подставная служба хоста над моделью хоста стенда и
настоящий слушатель сокета агента — тот, к которому бот ходит в работе.

    agent = await up(tmp_path, monkeypatch, sockdir)
    …                                  # бот соединяется с `agent.path`
    await down(agent)

Журнал действий — настоящий (`ActionLog` над базой роли), но то, что он записал, стенд видит и сам (`Seen.acts`):
читать таблицу журнала мимо операций стенду нельзя, а «каждое действие мира прошло провод и права» проверяется
по нему.

Выпуск поставки стенда — `VERSION` линии `LINE` у всех ролей (подмена атрибутов `awgbot.proto.release` до сборки):
эталоны называют установленную v1.2.3 и новую v1.3.0, а номер дерева до выпуска — прежней линии, ниже которой шлюз
команду сопряжения не принимает. Операции службы хоста, на которые у модели нет ответа, агент стенда помнит
(`Agent.unanswered`): из потоков сессий и тактов отказ `Unprogrammed` глотают широкие `except` модулей.

Лицо агента для мира — одно у роли в процессе тестов (`Agent`) и у роли в своём процессе (`remote.RemoteAgent`):
`api`, `model`, `host`, `path`, `clock`, `unanswered`, `tick`, `tasks`, `terminal`, `acts`. Сама роль со слушателем —
`Body`: её поднимает `lift` над любым клиентом службы хоста, в процессе тестов и в процессе роли одинаково.
"""
from __future__ import annotations

import contextlib
import functools
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator, Mapping

import pytest

from awgbot.agent import main as process
from awgbot.agent import serve
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import ModuleDef
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.identity import build as identity_build
from awgbot.agent.identity.model import PREFIX, Purpose
from awgbot.agent.kernel.wiring import Role
from awgbot.proto import release as own_release
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer
from tests5.kit import FakeClock
from tests5.kit.host import FakeHost
from tests5.roles import _make
from tests5.roles._make import Rig, assemble, register
from tools import agentcli

from .host import ServerHost

ZONE = "Asia/Yekaterinburg"            # пояс показа эталонов 4.2.0 (`config.TZ`): ключ `app.timezone` до сборки
# шаги старта роли сервера, чью сторону хоста модель хоста стенда ещё не отвечает (резолвер,
# сверка пиров с конфигом): главным они не нужны; перечень только сокращается — шаг, который
# прошёл, и новый непрошедший одинаково видны провалом. Своя роль — свой перечень (`up(unmodeled=…)`)
STARTS_UNMODELED = frozenset({"peers.sweep", "resolver.admin", "resolver.dropin"})
VERSION = "1.2.3"                    # выпуск поставки стенда — установленный в эталонах 4.2.0
LINE = "1.0.0"                       # его линия: выпуск 1.3.0 эталонов обновления — цель той же линии
DRAIN_S = 10.0                       # предел провала: обновление адаптера канала после остановки слушателя
STOP_S = 5.0                         # предел остановки долгой задачи модуля после `stop`, с


class Codes:
    """Выпуск кодов стенда: тело `TEST` и сквозной номер на все назначения (`CTEST0000001`, `FTEST0000002`, …) — как
    коды в лентах эталонов 4.2.0; форма — та же, что у случайных (буква назначения и `CODE_BODY` знаков)."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, purpose: Purpose) -> str:
        self.n += 1
        return f"{PREFIX[purpose]}TEST{self.n:07d}"


class Seen(ActionLog):
    """Журнал действий процесса, который помнит и свои строки: (актор, операция, исход)."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.acts: list[tuple[str, str, str]] = []

    def write(self, actor: str, op: str, *, target: str = "", outcome: str = "ok", req: str = "") -> None:
        super().write(actor, op, target=target, outcome=outcome, req=req)
        self.acts.append((actor, op, outcome))


@dataclass
class Body:
    """Собранная роль со слушателем — то, что живёт там, где роль исполняется (процесс тестов или процесс роли):
    исполнители модулей, такты, долгие задачи, терминал хоста и журнал действий."""
    rig: Rig
    server: UnixServer
    seat: serve.Seat
    log: Seen
    path: str
    clock: FakeClock
    stopped: bool = field(default=False, kw_only=True)
    _stop: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _running: list[threading.Thread] = field(default_factory=list, init=False, repr=False)

    def api(self, module: str) -> Any:
        """Исполнитель модуля в процессе — для операций `@internal`, как их зовут такты и соседи."""
        return self.rig.assembled.of(module).api

    def tick(self, job: str) -> Any:
        """Такт модуля роли руками (`<модуль>.<такт>` планировщика): время двигает мир стенда, а не планировщик."""
        for m in self.rig.assembled.modules:
            for j in m.jobs:
                if j.name == job:
                    fn: Callable[[], Any] = j.run
                    return fn()
        raise AssertionError(f"такта {job} у роли нет")

    def start(self, names: tuple[str, ...]) -> list[str]:
        """Долгие задачи роли с именами из `names` — каждая в своём потоке до `halt`; ответ — те, что у роли есть
        (имена задач пара называет общим перечнем, у каждой роли — свои)."""
        assert not self._running, "долгие задачи роли уже идут"
        self._stop = threading.Event()
        self._running = [threading.Thread(target=t.run, args=(self._stop,), name=t.name, daemon=True)
                         for m in self.rig.assembled.modules for t in m.tasks if t.name in names]
        for t in self._running:
            t.start()
        return [t.name for t in self._running]

    def halt(self) -> list[str]:
        """Остановить долгие задачи; ответ — имена тех, что не кончились за `STOP_S`."""
        self._stop.set()
        for t in self._running:
            t.join(STOP_S)
        alive = [t.name for t in self._running if t.is_alive()]
        self._running = []
        return alive

    @contextlib.contextmanager
    def tasks(self, names: tuple[str, ...]) -> Iterator[list[str]]:
        """Долгие задачи `names` до выхода из блока; не остановилась за `STOP_S` — провал."""
        found = self.start(names)
        try:
            yield found
        finally:
            alive = self.halt()
            assert not alive, f"долгие задачи не остановились за {STOP_S} с: {alive}"

    def terminal(self) -> join_api.Api:
        """`gw.join` от терминала хоста шлюза: диспетчер агента с классом клиента `cli` и журналом действий роли."""
        found = serve.dispatcher(self.rig.assembled, idem=DbIdem(self.rig.kernel), log=self.log)
        client = InProc(found, client="cli", part="cli", via=serve.PART)
        client.hello()
        keyed: Any = agentcli.Keyed(client, self.path)          # тот же ключ на вызов, что у команды установщика
        api: join_api.Api = agentcli.of(join_api.Api, "gw.join", keyed)
        return api

    def acts(self) -> list[tuple[str, str, str]]:
        """Журнал действий роли: (актор, операция, исход) по порядку записи."""
        return list(self.log.acts)


@dataclass
class Agent(Body):
    """Роль в процессе тестов: служба хоста — подставная над моделью мира в том же процессе."""
    host: FakeHost = field(kw_only=True)
    model: ServerHost = field(kw_only=True)
    nets: dict[str, Any] = field(default_factory=dict, kw_only=True)
    missed: list[str] = field(default_factory=list, kw_only=True)   # операции без ответа модели по порядку вызова
    boot: int = field(default=0, kw_only=True)                      # сколько из них — за шаги старта
    again: Callable[[], Awaitable["Agent"]] | None = field(default=None, kw_only=True)  # подъём заново (`restart`)
    before: list[str] = field(default_factory=list, kw_only=True)   # операции без ответа у прежних процессов роли

    def unanswered(self) -> list[str]:
        """Операции службы хоста без ответа модели, позванные после подъёма роли (по одной, в порядке первого
        вызова). Шаги старта сюда не входят: их непрошедшие сверяет `up` перечнем `unmodeled`. Роль после
        `restart` помнит и пробелы прежних процессов: перезапуск их не снимает."""
        return list(dict.fromkeys(self.before + self.missed[self.boot:]))


def _missing(host: FakeHost) -> list[str]:
    """Журнал операций, позванных без заданного ответа, — пишется в момент вызова, до отказа `Unprogrammed`."""
    script = host._script
    real = script.take
    missed: list[str] = []

    def take(op: str, args: Mapping[str, Any]) -> Any:
        if not script.programmed(op):
            missed.append(op)
        return real(op, args)
    setattr(script, "take", take)
    return missed


def _reopen(path: str | Path, defs: Any) -> Kernel:
    """База роли, которая уже есть: так её открывает вход процесса (`agent.main`) — таблицы есть, идут шаги
    схемы, а не создание."""
    kernel = Kernel(path)
    found: tuple[ModuleDef, ...] = tuple(defs)
    process._schema(kernel, found)
    return kernel


async def lift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, role: Role, host: Any,
               clock: FakeClock, nets: Mapping[str, Any] | None, zone: str, unmodeled: frozenset[str],
               codes: Callable[[Purpose], str], reopen: bool) -> Body:
    """Собрать роль над клиентом службы хоста `host` и поднять слушатель на `<sockdir>/agent.sock`. Выпуск не
    трогает: его ставит тот, кто поднимает (стенд в процессе тестов — подменой, процесс роли — заданием запуска).
    Прочее — как у `up`."""
    conf = Path(tmp_path) / "etc" / "agent" / "schedule.yaml"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"timezone: {zone}\n", encoding="utf-8")
    # сборка роли зовёт сборку identity без выпуска кодов — его даёт стенд, подменой сборки до сборки роли
    monkeypatch.setattr(identity_build, "build", functools.partial(identity_build.build, new_code=codes))
    with pytest.MonkeyPatch.context() as once:
        if reopen:
            once.setattr(_make, "kernel_db", _reopen)
        rig = assemble(tmp_path, monkeypatch, role, host=host, clock=clock, nets=nets, actor=call_actor)
    register(rig)
    # шаги старта — как у входа процесса: без них нет того, что роль заводит сама (служебный профиль);
    # непрошедший шаг, которого нет в перечне неотвечаемых, у стенда — провал, а не строка журнала
    failed = starts.run(rig.assembled.modules, after_listen=False)
    log = Seen(rig.kernel, target_of=rig.assembled.guard.target_of, clock=rig.clock.now)
    seat = serve.Seat(rig.assembled)
    path = os.path.join(sockdir, "agent.sock")
    server = serve.listener(rig.assembled, bot_uid=os.getuid(), idem=DbIdem(rig.kernel), log=log, seat=seat,
                            path=path)
    await server.start()
    failed |= starts.run(rig.assembled.modules, after_listen=True)
    if failed != unmodeled:
        await server.close()
        rig.kernel.close()
        raise AssertionError(f"шаги старта не прошли: {sorted(failed)}, ждали {sorted(unmodeled)}")
    return Body(rig, server, seat, log, path, rig.clock)


async def up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, role: Role = "server",
             clock: FakeClock | None = None, model: ServerHost | None = None,
             nets: Mapping[str, Any] | None = None, zone: str = ZONE,
             unmodeled: frozenset[str] = STARTS_UNMODELED, codes: Codes | None = None,
             reopen: bool = False) -> Agent:
    """Поднять роль и слушатель на `<sockdir>/agent.sock` (путь короче предела AF_UNIX). Регистрация — как у
    входа процесса: такты запоминаются планировщиком, но сами не идут — время двигает мир стенда. `zone` — пояс
    показа: настройка читается только при сборке, после подъёма его не сменить. `unmodeled` — шаги старта, которые
    у этой роли не проходят на модели хоста стенда (умолчание — перечень роли сервера). `codes` — выпуск кодов
    роли (перезапуск продолжает её счёт: иначе новый процесс выдал бы уже выданный код). `reopen` — база роли уже
    есть (перезапуск): сборка стенда ролей создаёт схему заново, вход процесса — открывает существующую."""
    clock = clock if clock is not None else FakeClock()
    codes = codes if codes is not None else Codes()
    found = model if model is not None else ServerHost()
    if found.moment is None:
        found.moment = clock.moment
    host = found.fake()
    missed = _missing(host)
    monkeypatch.setattr(own_release, "VERSION", VERSION)
    monkeypatch.setattr(own_release, "LINE", LINE)
    body = await lift(tmp_path, monkeypatch, sockdir, role=role, host=host, clock=clock, nets=nets, zone=zone,
                      unmodeled=unmodeled, codes=codes, reopen=reopen)
    again = functools.partial(up, tmp_path, monkeypatch, sockdir, role=role, clock=clock, model=found, nets=nets,
                              zone=zone, unmodeled=unmodeled, codes=codes, reopen=True)
    return Agent(body.rig, body.server, body.seat, body.log, body.path, body.clock, host=host, model=found,
                 nets=dict(nets or {}), missed=missed, boot=len(missed), again=again)


async def down(agent: Body) -> None:
    """Остановка — как у входа процесса: слушатель, начатые обновления адаптера канала, база. Вторая остановка
    того же процесса — ничего."""
    if agent.stopped:
        return
    agent.stopped = True
    try:
        await agent.server.close()
        await agent.seat.drain(DRAIN_S)
    finally:
        agent.rig.kernel.close()


async def restart(agent: Agent, *, stopped: Callable[[], None] | None = None) -> Agent:
    """Служба хоста перезапустила роль: процесс остановлен, новый поднят над той же базой, тем же каталогом, той же
    моделью хоста и теми же часами. `stopped` — что случилось на хосте, пока роли не было (метки установщика).
    Ответ — новый процесс; прежний больше не отвечает."""
    assert agent.again is not None, "роль поднята не через `up` — поднять заново нечем"
    await down(agent)
    if stopped is not None:
        stopped()
    fresh = await agent.again()
    fresh.before = agent.unanswered()
    return fresh


__all__ = ["Agent", "Body", "Codes", "DRAIN_S", "LINE", "STARTS_UNMODELED", "STOP_S", "Seen", "VERSION", "ZONE",
           "down", "lift", "restart", "up"]

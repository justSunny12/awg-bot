"""Роль шлюза, собранная над временной базой ядра так, как её собирает вход процесса агента.

Ядро — настоящее: база со схемой всех модулей роли (`roles.defs`), очередь событий `events.Queue` в строгом режиме,
планировщик `sched.Scheduler` над подставным исполнителем расписания (он только запоминает задания), настройки
`conf.Files` над пустым каталогом частей с объявлениями роли — тот же объект модулям как `Conf` и модулю
`settings` как `Table`. Часы стоят (`FakeClock`). Служба хоста — настоящий `HostClient`, у которого любой вызов
любого модуля отказывает так, как отказывает клиент при лежащем сокете (`unavailable{why: connect}`).

Места портов, которые сборка раздаёт модулям, записываются: `Rig.places` — все `Bind`, созданные функцией роли.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import pytest

from awgbot.agent import roles
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import EmitError, Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.sched import Scheduler
from awgbot.agent.kernel.wiring import Base, Bind, ModuleDef
from awgbot.agent.settings import model as settings_model
from awgbot.proto.errors import RemoteError
from tests5.kit import FakeClock, kernel_db
from tests5.kit.events import owner_of, shipped

KERNEL_OWNER = "agent.kernel"


class Engine:
    """Исполнитель расписания: задания только запоминаются, время само не идёт."""

    def __init__(self) -> None:
        self.added: list[str] = []

    def add_job(self, func: Any, trigger: str, **kw: Any) -> None:
        self.added.append(str(kw.get("id", "")))


class Down:
    """Договор модуля службы хоста, у которого сокет лежит: любой вызов — отказ провода `unavailable`."""

    def __init__(self, module: str) -> None:
        self._module = module

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> Any:
            raise RemoteError("unavailable", {"why": "connect"}, via="core")
        return call


def down_host() -> HostClient:
    """Клиент службы хоста, который ни одного вызова не исполняет."""
    return HostClient(lambda module, api, waiting: Down(module), lambda: None)


class Watched(Queue):
    """Очередь процесса, которая помнит выпущенное и всё, что каталог отверг (строгий режим отвергает на месте,
    но такт или шаг старта вправе поймать отказ — тест видит его и тогда)."""

    def __init__(self, kernel: Kernel, **kw: Any) -> None:
        super().__init__(kernel, **kw)
        self.emitted: list[tuple[str, str]] = []
        self.signalled: list[str] = []
        self.refused: list[str] = []

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None,
             **kw: Any) -> tuple[int, ...]:
        try:
            got = super().emit(kind, variant, fields, **kw)
        except EmitError as e:
            self.refused.append(str(e))
            raise
        self.emitted.append((kind, variant))
        return got

    def signal(self, name: str, fields: Mapping[str, object] | None = None) -> None:
        try:
            super().signal(name, fields)
        except EmitError as e:
            self.refused.append(str(e))
            raise
        self.signalled.append(name)

    def foreign(self, modules: tuple[str, ...]) -> list[str]:
        """Выпущенные события, чей владелец в каталоге — не модуль роли и не ядро."""
        catalog = shipped()
        owners = {owner_of(m) for m in modules} | {KERNEL_OWNER}
        return [f"{kind}: владелец {catalog.owner(kind) or '—'}" for kind, _ in self.emitted
                if not catalog.has(kind) or catalog.owner(kind) not in owners]


@dataclass
class Rig:
    assembled: roles.Assembled
    defs: tuple[ModuleDef, ...]
    base: Base
    kernel: Kernel
    queue: Watched
    sched: Scheduler
    engine: Engine
    conf: Files
    clock: FakeClock
    places: list[Any] = field(default_factory=list)

    def names(self) -> tuple[str, ...]:
        return tuple(m.name for m in self.assembled.modules)


def assemble(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """Собрать роль шлюза. Порядок — входа процесса: ядро, очередь, планировщик со слоями роли, основание, сборка."""
    places: list[Any] = []

    class Recorded(Bind[Any]):
        def __init__(self, name: str) -> None:
            super().__init__(name)
            self.label = name
            places.append(self)

    found = roles.defs("gateway")
    clock = FakeClock()
    kernel = kernel_db(Path(tmp_path) / "agent.db", found)
    conf = Files(Path(tmp_path) / "etc")
    conf.declare(settings_model.collect(tuple(d.model for d in found)))
    queue = Watched(kernel, clock=clock.clock, strict=True, owner="notify.eventq")
    engine = Engine()
    sched = Scheduler(engine, conf, role="gateway", monotonic=clock.monotonic, clock=clock.clock)
    sched.layers(roles.GATEWAY_ORDER)
    base = Base(role="gateway", kernel=kernel, clock=clock.clock, events=queue.emitter, conf=conf,
                timer=sched.timer(), actor=lambda: None, strict=True)
    monkeypatch.setattr(roles, "Bind", Recorded)
    site = roles.Site(queue=queue, files=conf, setting_changed=sched.setting_changed,
                      data_dir=Path(tmp_path) / "data", conf_dir=None, ui_dir=None, fresh=lambda: True)
    assembled = roles.gateway(base, down_host(), site)
    return Rig(assembled, found, base, kernel, queue, sched, engine, conf, clock, places)


def _bodyless() -> None:
    """Образец тела-заглушки договора."""
    ...


def u42_pending() -> bool:
    """Переходный пакет лежит в поставке, а его сборка для шлюза ещё без тела (одна докстрока): блок пакета в роли
    тогда не собран, и проверки, которым он нужен, ждут. Тело появилось — ожидание кончается само."""
    if roles.upgrade42() is None:
        return False
    from awgbot.upgrade42 import build as u42_build
    return u42_build.gateway.__code__.co_code == _bodyless.__code__.co_code


U42_WAITS = "переходный пакет в поставке без тела сборки шлюза — блок пакета в роли не собран"


def watch_owners(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Видеть, какие проверки и реакции владельцев настроек дошли до вызова: порт `settings.Owners` строится тем же
    `Owners.of` над тем, что дала функция роли, но каждая проверка и реакция сначала отмечается в ответе
    (`("check" | "react", ключ)`), а потом исполняется как есть. Звать до `assemble`."""
    from dataclasses import replace

    from awgbot.agent.settings import serves as settings_serves
    reached: list[tuple[str, str]] = []
    real_of = settings_serves.Owners.of

    def seen(kind: str, key: str, fn: Any) -> Any:
        def call(*args: Any) -> Any:
            reached.append((kind, key))
            return fn(*args)
        return call

    def of(built: Any) -> Any:
        marked = [replace(m, setting_checks={k: seen("check", k, f) for k, f in m.setting_checks.items()},
                          setting_reacts={k: seen("react", k, f) for k, f in m.setting_reacts.items()})
                  for m in built]
        return real_of(marked)

    monkeypatch.setattr(settings_serves.Owners, "of", of)
    return reached


class Stop(threading.Event):
    """Сигнал остановки долгой задачи, который замечает, что задача на него посмотрела (`wait` или `is_set` из
    чужого потока): так тест знает, что задача пошла и дошла до своего ожидания, — без паузы по часам."""

    def __init__(self) -> None:
        super().__init__()
        self.looked = threading.Event()
        self._mine = threading.get_ident()

    def _mark(self) -> None:
        if threading.get_ident() != self._mine:
            self.looked.set()

    def is_set(self) -> bool:
        self._mark()
        return super().is_set()

    def wait(self, timeout: float | None = None) -> bool:
        self._mark()
        return super().wait(timeout)


__all__ = ["Down", "Engine", "Rig", "Stop", "U42_WAITS", "Watched", "assemble", "down_host", "u42_pending",
           "watch_owners"]

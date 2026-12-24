"""Роль агента (шлюз или сервер), собранная над временной базой ядра так, как её собирает вход процесса агента.

Ядро — настоящее: база со схемой всех модулей роли (`roles.defs`), очередь событий `events.Queue` в строгом режиме,
планировщик `schedrun.Scheduler` над подставным исполнителем расписания (он только запоминает задания), настройки
`conf.Files` над пустым каталогом частей с объявлениями роли — тот же объект модулям как `Conf` и модулю
`settings` как `Table`. Часы стоят (`FakeClock`). Служба хоста — настоящий `HostClient`, у которого любой вызов
любого модуля отказывает так, как отказывает клиент при лежащем сокете (`unavailable{why: connect}`).

Места портов, которые сборка раздаёт модулям, записываются: `Rig.places` — все `Bind`, созданные функцией роли;
`Rig.calls` — именованные аргументы, с которыми функция роли позвала сборку каждого модуля (то, что типом не ловится:
какой каталог, какой договор). Транспорт слушателя канала слотов, который называет роль (TCP), после записи в
`calls` подменяется транспортом без сети (`Quiet`): TCP в тесте роли открыл бы настоящие сокеты.

Стенд экранов бота поднимает ту же роль со своими частями: `host` — клиент службы хоста (подставной над моделью
хоста стенда), `clock` — часы, которые двигает его мир, `nets` — сетевые порты сборок по имени модуля (`updates`,
`notify.mail`, `resolver`, …): названный ролью порт после записи в `calls` подменяется так же, как транспорт слотов.
Без них — лежащая служба хоста, стоящие часы и сеть, названная ролью; актора вызова у модулей нет (`actor`).
"""
from __future__ import annotations

import ast
import inspect
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Mapping

import pytest

from awgbot.agent import roles
from awgbot.agent.roles import gateway as gateway_role, server as server_role
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import EmitError, Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import Base, Bind, ModuleDef, Role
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
    site: roles.Site
    places: list[Any] = field(default_factory=list)
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)

    def names(self) -> tuple[str, ...]:
        return tuple(m.name for m in self.assembled.modules)


class _Silent:
    """Слушатель без соединений: `accept` ждёт закрытия слушателя или своего срока и отдаёт «соединения нет»."""

    def __init__(self) -> None:
        self._closed = threading.Event()

    def accept(self, timeout_s: float) -> None:
        self._closed.wait(timeout_s)
        return None

    def close(self) -> None:
        self._closed.set()


class Quiet:
    """Транспорт слушателя канала слотов без сети (`slots.channel.transport.Transport`)."""

    def listen(self, addr: str, port: int) -> _Silent:
        return _Silent()


ROLE_MODULES: Mapping[Role, ModuleType] = {"gateway": gateway_role, "server": server_role}


def _record_builds(module: ModuleType, calls: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
                   nets: Mapping[str, Any] | None = None) -> None:
    """Сборки модулей, которые зовёт функция роли, записывают свои именованные аргументы в `calls` (имя модуля на
    проводе → аргументы) и зовут настоящую сборку; слотам — с транспортом `Quiet` вместо названного ролью, модулю
    из `nets` — с его сетевым портом `net` вместо названного ролью."""
    swap = dict(nets or {})
    seen: dict[str, ModuleType] = {}
    for value in vars(module).values():
        if isinstance(value, ModuleType) and value.__name__.endswith(".build") and callable(getattr(value, "build", None)):
            seen[value.__name__] = value
    for path, mod in seen.items():
        name = path.removeprefix("awgbot.agent.").removesuffix(".build")

        def wrapped(*args: Any, _real: Any = mod.build, _name: str = name, **kw: Any) -> Any:
            calls[_name] = dict(kw)                      # до подмены: что назвала роль
            if _name == "slots":
                kw["transport"] = Quiet()
            if _name in swap:
                kw["net"] = swap[_name]
            return _real(*args, **kw)
        monkeypatch.setattr(mod, "build", wrapped)
    unknown = sorted(set(swap) - {p.removeprefix("awgbot.agent.").removesuffix(".build") for p in seen})
    if unknown:
        raise AssertionError(f"сетевые порты для модулей, которых роль не собирает: {unknown}")


def assemble(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: Role = "gateway", *, host: Any = None,
             clock: FakeClock | None = None, nets: Mapping[str, Any] | None = None,
             actor: Callable[[], str | None] | None = None) -> Rig:
    """Собрать роль. Порядок — входа процесса: ядро, очередь, планировщик со слоями роли, основание, сборка.
    У сервера каталог данных и каталог частей — во временном каталоге (каталог частей — тот же, что у `Files`).
    `host` — клиент службы хоста (`None` — `down_host()`), `clock` — часы (`None` — `FakeClock()`), `nets` — сетевые
    порты сборок по имени модуля, `actor` — актор вызова для модулей (`None` — актора нет: вызовы идут мимо
    диспетчера; стенду со слушателем — актор вызова провода, `kernel.actor.call_actor`, как у входа процесса)."""
    places: list[Any] = []
    calls: dict[str, dict[str, Any]] = {}

    class Recorded(Bind[Any]):
        def __init__(self, name: str) -> None:
            super().__init__(name)
            self.label = name
            places.append(self)

    found = roles.defs(role)
    clock = clock if clock is not None else FakeClock()
    kernel = kernel_db(Path(tmp_path) / "agent.db", found)
    etc = Path(tmp_path) / "etc"
    conf = Files(etc)
    conf.declare(settings_model.collect(tuple(d.model for d in found)))
    queue = Watched(kernel, clock=clock.clock, strict=True, owner="notify.eventq")
    engine = Engine()
    sched = Scheduler(engine, conf, role=role, monotonic=clock.monotonic, clock=clock.clock)
    sched.layers(roles.ORDER[role])
    base = Base(role=role, kernel=kernel, clock=clock.clock, events=queue.emitter, conf=conf,
                timer=sched.timer(), actor=actor if actor is not None else (lambda: None), strict=True)
    module = ROLE_MODULES[role]
    monkeypatch.setattr(module, "Bind", Recorded)
    _record_builds(module, calls, monkeypatch, nets)
    if role == "server":
        data = Path(tmp_path) / "data"
        data.mkdir(parents=True, exist_ok=True)
        etc.mkdir(parents=True, exist_ok=True)
        site = roles.Site(queue=queue, files=conf, setting_changed=sched.setting_changed, data_dir=data, conf_dir=etc)
    else:
        site = roles.Site(queue=queue, files=conf, setting_changed=sched.setting_changed,
                          data_dir=Path(tmp_path) / "data", conf_dir=None, fresh=lambda: True)
    assembled = getattr(module, role)(base, host if host is not None else down_host(), site)
    return Rig(assembled, found, base, kernel, queue, sched, engine, conf, clock, site, places, calls)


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


LIMIT_S = 10.0                     # предел провала: задача, которая не стартует или не останавливается


def register(rig: Rig) -> None:
    """Регистрация, как у входа процесса: порт `Writes`, такты всех модулей, коммиты ядра — планировщику."""
    rig.sched.writes_by(rig.assembled.writes.get())
    rig.sched.add_all(tuple(j for m in rig.assembled.modules for j in m.jobs))
    rig.kernel.on_commit(rig.sched.committed)


def rank(rig: Rig) -> dict[str, int]:
    return {name: i for i, name in enumerate(rig.names())}


def place(rig: Rig, label: str) -> Any:
    found = [p for p in rig.places if p.label == label]
    assert len(found) == 1, f"место порта {label} создано {len(found)} раз"
    return found[0]


def handed(rig: Rig) -> dict[str, tuple[str, Bind[Any]]]:
    """Место порта → (владелец, место). Имя — модуль, чьей сборке функция роли передала место, и имя аргумента (у
    словаря мест — ещё ключ); `kernel.writes` — поле собранной роли. Владелец берётся из того, какая сборка получила
    место, а не из метки `Bind`: метка — строка, её опечатку или перестановку тип не видит."""
    out: dict[str, tuple[str, Bind[Any]]] = {"kernel.writes": ("kernel", rig.assembled.writes)}
    for mod, kw in rig.calls.items():
        for arg, value in kw.items():
            if isinstance(value, Bind):
                out[f"{mod}.{arg}"] = (mod, value)
            elif isinstance(value, dict):
                out.update({f"{mod}.{arg}.{k}": (mod, b) for k, b in value.items() if isinstance(b, Bind)})
    return out


def executors(got: Any) -> tuple[Any, ...]:
    """Исполнения места: перечень — как есть, одно — кортежем из одного."""
    return got if isinstance(got, tuple) else (got,)


def bind_calls(role: Role) -> int:
    """Сколько мест портов создаёт функция роли: вызовы `Bind(…)` в тексте её модуля, любой записью."""
    tree = ast.parse(inspect.getsource(ROLE_MODULES[role]))
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call)
               and ((isinstance(n.func, ast.Name) and n.func.id == "Bind")
                    or (isinstance(n.func, ast.Attribute) and n.func.attr == "Bind")))


def sample(decl: settings_model.Setting[object]) -> str:
    """Слово записи, которое проходит объявление ключа (до проверки владельца): тумблер — противоположный умолчанию,
    число — умолчание, слово — умолчание или первое из ряда; пустое слово — имя интерфейса (`str` до 15 знаков)."""
    lim = decl.limits
    if isinstance(decl.default, bool):
        return "false" if decl.default else "true"
    if getattr(lim, "choices", None):
        return str(lim.choices[-1])
    text = str(decl.default)
    return text if text else "awg9"


def run_task(task: Any) -> tuple[list[str], bool, bool]:
    """(исключения задачи, посмотрела ли она на сигнал остановки до него, кончилась ли после него)."""
    stop = Stop()
    errors: list[str] = []

    def body() -> None:
        try:
            task.run(stop)
        except BaseException as e:                             # noqa: BLE001 — задача не вправе падать
            errors.append(f"{type(e).__name__}: {e}")

    t = threading.Thread(target=body, daemon=True)
    t.start()
    for _ in range(int(LIMIT_S / 0.01)):                       # до факта: посмотрела на сигнал или кончилась
        if stop.looked.wait(0.01) or not t.is_alive():
            break
    looked = stop.looked.is_set()
    stop.set()
    if getattr(task, "wake", None) is not None:              # как у ядра: побудка задачи на остановку
        task.wake()
    t.join(LIMIT_S)
    return errors, looked, not t.is_alive()


def watchers_alive() -> list[threading.Thread]:
    """Живые потоки наблюдателя файлов: исполнитель и читатели каталогов. Поток `InotifyFD` (Linux) не в счёт: он
    один на процесс, общий всем наблюдателям, и библиотека его не останавливает — слежение снимает читатель каталога;
    первый в процессе наблюдатель заводит его навсегда, и проверка «потоков не прибавилось» без этого зависела бы от
    порядка тестов."""
    return [t for t in threading.enumerate()
            if type(t).__module__.startswith("watchdog") and type(t).__name__ != "InotifyFD" and t.is_alive()]


__all__ = ["Down", "Engine", "LIMIT_S", "Quiet", "ROLE_MODULES", "Rig", "Stop", "Watched", "assemble", "bind_calls",
           "down_host", "executors", "handed", "place", "rank", "register", "run_task", "sample", "watch_owners",
           "watchers_alive"]

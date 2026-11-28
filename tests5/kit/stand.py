"""Стенд одного модуля: модуль поднят своей сборкой (`build.py` → `Built`) поверх подставного.

    st = stand(updates_build.build, "updates", tmp_path,
               host=fake(updates_host.Host),                  # сторона хоста модуля — по протоколу `_host`
               slots=fake(slots_api.Api), routing=None, migration=None,
               telegram=fake(telegram_api.Api),
               settings={"app.updates.poll_hour": 4})
    st.api.check()                                            # операция — вызов исполнителя модуля
    assert st.events.kinds() == [("evt_softwareUpdate_available", "")]
    st.commit_of("slots"); assert st.sched.run_woken() == ("updates.fleet",)

Что даёт `Base` стенда: роль; ядро над временной базой со схемой этого модуля и служб ядра; стоящие
часы (`st.clock.shift(...)`); `EventLog` — выпуск по каталогу в строгом режиме; `DictConf` —
объявленные настройки модуля со значениями теста; `Timer` подставного планировщика; актора
вызова (`st.act_as("telegram:100200300")`); `strict=True`.

Остальные аргументы `build` — именами его подписи: договоры соседей (`fake(Api)`), места своих
портов (`bound(...)`, `plugged(...)`), сторона хоста, сеть наружу. Аргумент не по подписи —
`AssertionError` до вызова. Сборка отдала не `Built` или не под своим именем — `AssertionError`.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit, Kernel
from awgbot.agent.kernel.wiring import Base, Bind, Built, ModuleDef, Plug, Role, Start

from .clock import FakeClock
from .conf import DictConf
from .db import kernel_db, module_def
from .events import EventLog
from .sched import ManualSched


def bound(impl: Any, name: str = "port") -> Bind[Any]:
    """Место порта с поставленным исполнением (обычно — `fake(Порт)`)."""
    place: Bind[Any] = Bind(name)
    place.put(impl)
    return place


def unbound(name: str = "port") -> Bind[Any]:
    """Место порта без исполнения: взять его — `AssemblyError` (сборка забыла `put`)."""
    return Bind(name)


def plugged(absent: Any, impl: Any = None) -> Plug[Any]:
    """Место порта соседа по соединению: `absent` — исполнение «соседа нет», `impl` — подключён."""
    place: Plug[Any] = Plug(absent)
    place.plug(impl)
    return place


def _order(role: str) -> tuple[str, ...] | None:
    from awgbot.agent.roles import ORDER
    names = ORDER.get(role)                              # type: ignore[call-overload]
    return None if names is None else tuple(names)


@dataclass
class Stand:
    built: Built[Any]
    extra: tuple[Built[Any], ...]
    base: Base
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    conf: DictConf
    sched: ManualSched
    definition: ModuleDef
    _actor: list[str | None] = field(default_factory=lambda: [None])

    @property
    def api(self) -> Any:
        return self.built.api

    @property
    def name(self) -> str:
        return self.built.name

    def act_as(self, actor: str | None) -> None:
        """Актор следующих вызовов (`Base.actor()`); `None` — без актора (такт, шаг старта)."""
        self._actor[0] = actor

    def start(self, *, after_listen: bool | None = None) -> tuple[str, ...]:
        """Исполнить шаги старта модуля по порядку объявления: сначала без `after_listen`, затем с
        ним (`after_listen=False/True` — только одну группу). Отказ шага поднимается как есть."""
        groups: Sequence[bool] = (False, True) if after_listen is None else (after_listen,)
        ran: list[str] = []
        for group in groups:
            step: Start
            for step in self.built.starts:
                if step.after_listen is group:
                    step.run()
                    ran.append(step.name)
        return tuple(ran)

    def tick(self, name: str) -> Any:
        return self.sched.tick(name)

    def commit_of(self, *owners: str, counters: bool = False) -> None:
        """Слово теста: закоммичена транзакция соседей `owners` (пусто — оператор всей базы)."""
        self.sched.committed(Commit(COUNTERS if counters else DATA, frozenset(owners)))

    def remarks(self) -> tuple[Any, ...]:
        return self.built.remarks() if self.built.remarks is not None else ()


def stand(build: Callable[..., Any], name: str, tmp_path: str | Path, *, role: Role = "server",
          settings: dict[str, object] | None = None, clock: FakeClock | None = None, strict: bool = True,
          definition: ModuleDef | None = None, neighbours: dict[str, Any] | None = None,
          **deps: Any) -> Stand:
    """Поднять модуль `name` его сборкой `build` (аргументы сверх `base` — `deps`). `definition` —
    объявление модуля, если оно не по форме пакета `awgbot.agent.<имя>` (самопроверка обвязки). `neighbours` —
    те же аргументы сборки словарём: для соседа, чьё имя аргумента занято самим стендом (`settings`, `clock`,
    `role`, `strict`, `definition`)."""
    if neighbours:
        both = set(neighbours) & set(deps)
        if both:
            raise AssertionError(f"{name}: аргументы сборки названы дважды — {sorted(both)}")
        deps = {**deps, **neighbours}
    definition = definition or module_def(name)
    conf = DictConf(tuple(getattr(definition.model, "SETTINGS", ())), settings)   # ошибки теста — до базы
    try:
        inspect.signature(build).bind(object(), **deps)
    except TypeError as e:
        raise AssertionError(f"{name}: аргументы стенда не по подписи build — {e}") from None
    clock = clock or FakeClock()
    kernel = kernel_db(Path(tmp_path) / "agent.db", (definition,))
    events = EventLog(name, kernel=kernel, strict=strict)
    sched = ManualSched(name, role=role, order=_order(role))
    actor: list[str | None] = [None]
    base = Base(role=role, kernel=kernel, clock=clock.clock, events=events, conf=conf, timer=sched.timer(),
                actor=lambda: actor[0], strict=strict)
    made = build(base, **deps)
    own, extra = (made[0], tuple(made[1:])) if isinstance(made, tuple) else (made, ())
    if not isinstance(own, Built):
        raise AssertionError(f"{name}: build отдал {type(own).__name__}, а не Built")
    if own.name != name:
        raise AssertionError(f"{name}: build отдал Built под именем {own.name!r}")
    sched.add_all(own.jobs)
    kernel.on_commit(sched.committed)
    conf.on_change = sched.setting_changed
    return Stand(own, extra, base, kernel, clock, events, conf, sched, definition, actor)


__all__ = ["Stand", "bound", "plugged", "stand", "unbound"]

"""Планировщик, чьи такты исполняет сам тест: объект на месте `Base.timer` и подписчик коммита.

Регистрация тактов модуля (`add_all(built.jobs)`) проверяет правила договора тактов
(`kernel/sched.py`, шапка), которые видны без времени:

- имя — «<модуль>.<такт>» своего модуля, не занято дважды; иначе `JobError`;
- сетевой такт (`network=True`) без сдвига (`jitter`) не регистрируется — `JobError`;
- имя в `wake` — модуль НИЖЕ модуля такта по порядку слоёв роли (`agent.roles.ORDER`); свой или
  верхний — `AssemblyError`; модуля в роли нет — имя пропускается;
- такт с `roles`, где роли стенда нет, не регистрируется.

Время не идёт само: `tick(имя)` исполняет такт сейчас (ответ — момент, который такт попросил
для следующего запуска, он же в `asked[имя]`). «Разбудить такт» — как у договора: коммит
нижнего модуля, названного в `wake` (`committed(Commit)` — стенд подписывает его на коммиты ядра;
`Stand.commit_of("devices")` — слово теста «закоммитил сосед»), коммит без владельца — будит
все такты с `wake`, коммит вида «счётчики» — только такты с `wake_counters`, свой коммит такт
не будит. Разбуженные — `woken()`, исполнить их — `run_woken()`. Просьбы модуля к планировщику
(`Timer.wake/after/cancel`) записываются в `requests`; имя не своего модуля — `JobError`.
"""
from __future__ import annotations

import re
from typing import Sequence

from awgbot.agent.kernel.db import COUNTERS, Commit
from awgbot.agent.kernel.sched import Job, JobError
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.proto.types import Moment

_TICK = re.compile(r"[a-z][a-z0-9_]*")


class _Timer:
    def __init__(self, sched: "ManualSched") -> None:
        self._sched = sched

    def wake(self, name: str) -> None:
        self._sched._own_job(name)
        self._sched.requests.append(("wake", name, 0, 0))
        self._sched._woken.add(name)

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        self._sched._own_job(name)
        seconds, jitter = max(0, seconds), max(0, jitter)            # как у ядра: отрицательное — ноль
        self._sched.requests.append(("after", name, seconds, jitter))
        self._sched.pending[name] = (seconds, jitter)

    def cancel(self, name: str) -> None:
        self._sched._own_job(name)
        self._sched.requests.append(("cancel", name, 0, 0))
        self._sched.pending.pop(name, None)

    def monitor_s(self) -> int:
        return self._sched.monitor_s


class ManualSched:
    """Такты одного модуля под рукой теста."""

    def __init__(self, module: str, *, role: str = "server", order: Sequence[str] | None = None) -> None:
        self.monitor_s = 180                     # период такта `monitor`, с (умолчание настройки — 3 мин); тест меняет
        self.module = module
        self.role = role
        self.order = tuple(order) if order is not None else None
        self.jobs: dict[str, Job] = {}
        self.requests: list[tuple[str, str, int, int]] = []     # (просьба, такт, секунды, сдвиг)
        self.pending: dict[str, tuple[int, int]] = {}             # отложенные `after`: такт → (секунды, сдвиг)
        self.asked: dict[str, Moment] = {}                        # момент, который такт вернул
        self.runs: list[str] = []
        self.rethought: list[str] = []                            # такты, чьё расписание пересчитано
        self._woken: set[str] = set()
        self._wake: dict[str, frozenset[str]] = {}               # такт → модули роли, чей коммит его будит

    # ── регистрация ──────────────────────────────────────────────────────────
    def add_all(self, jobs: Sequence[Job]) -> None:
        for job in jobs:
            self._check(job)
            if job.roles and self.role not in job.roles:
                continue
            self.jobs[job.name] = job
            self._wake[job.name] = frozenset(n for n in job.wake if self.order is None or n in self.order)

    def _check(self, job: Job) -> None:
        prefix = self.module + "."
        if not job.name.startswith(prefix) or not _TICK.fullmatch(job.name[len(prefix):]):
            raise JobError(f"{job.name}: имя такта — «{self.module}.<такт>»")
        if job.name in self.jobs:
            raise JobError(f"{job.name}: имя занято")
        if job.network and job.jitter <= 0:
            raise JobError(f"{job.name}: сетевой такт без сдвига")
        if job.jitter < 0:
            raise JobError(f"{job.name}: сдвиг — от нуля")
        for name in job.wake:
            if name == self.module:
                raise AssemblyError(f"{job.name}: свой модуль в wake")
            if self.order is None or name not in self.order:
                continue
            if self.module in self.order and self.order.index(name) > self.order.index(self.module):
                raise AssemblyError(f"{job.name}: wake называет модуль выше — {name}")

    def _own_job(self, name: str) -> None:
        if not name.startswith(self.module + "."):
            raise JobError(f"{name}: такт не своего модуля")
        if name not in self.jobs:
            raise JobError(f"{name}: такта нет")

    def timer(self) -> _Timer:
        return _Timer(self)

    # ── «разбудить такт» ─────────────────────────────────────────────────────
    def committed(self, commit: Commit) -> None:
        for job in self.jobs.values():
            if not self._wake[job.name]:
                continue
            if commit.kind == COUNTERS and not job.wake_counters:
                continue
            if not commit.owners or self._wake[job.name] & commit.owners:
                self._woken.add(job.name)

    def setting_changed(self, keys: Sequence[str]) -> None:
        """Настройка модуля изменилась: пересчёт расписаний тактов, назвавших её в `rethink`."""
        for job in self.jobs.values():
            if any(d.key in keys for d in job.rethink):
                self.rethought.append(job.name)

    def woken(self) -> tuple[str, ...]:
        return tuple(name for name in self.jobs if name in self._woken)

    # ── исполнение ───────────────────────────────────────────────────────────
    def tick(self, name: str) -> Moment | None:
        """Исполнить такт сейчас; ответ — момент, который он попросил."""
        job = self.jobs.get(name)
        if job is None:
            raise AssertionError(f"такта {name!r} нет (есть {sorted(self.jobs)})")
        self._woken.discard(name)
        self.pending.pop(name, None)
        self.runs.append(name)
        at = job.run()
        if at is not None:
            self.asked[name] = at
        return at

    def run_woken(self) -> tuple[str, ...]:
        names = self.woken()
        for name in names:
            self.tick(name)
        return names

    def when(self, name: str) -> object:
        """Расписание такта (функция над настройками — посчитанная сейчас)."""
        job = self.jobs[name]
        return job.when() if callable(job.when) else job.when


__all__ = ["ManualSched"]

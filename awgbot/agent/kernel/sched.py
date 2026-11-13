"""sched.py — договор тактов: чем модуль описывает свою периодическую работу
и как ядро её запускает.

Такт принадлежит модулю: модуль отдаёт свои такты функцией `jobs()`, ядро их
собирает (`collect`), проверяет и ставит в расписание (`Sched`). Правил три,
и все — в одном месте, а не в каждом такте:

- **сбой такта** — исключение такта планировщик не роняет и расписание такта
  не снимает: строка в журнал с именем такта, следующий запуск — по
  расписанию. Свой `try` вокруг тела такту не нужен;
- **джиттер сетевым** — такт, который ходит в сеть, обязан назвать случайный
  сдвиг запуска: строго периодический запрос выглядит маячком. Без сдвига
  такой такт не регистрируется;
- **один запуск за раз** — опоздавшие запуски такта схлопываются в один, два
  его запуска одновременно не идут.

Исполнитель расписания — планировщик APScheduler, тот же, что у прежних
заданий; ядро его не импортирует, а получает готовым: создаёт его сборка
процесса агента (там же, где прежний планировщик роли, с поясом установки) и
она же запускает. Такт — обычная функция, не корутина: планировщик исполняет
её в потоке. Прежние задания сюда не переносятся — такт переезжает вместе со
своим модулем.

Свои такты ядра (`own_jobs`): уборка журнала действий и исходов действий и —
у сборки с очередью событий — её два такта: письмо по срочному событию, которое
никто не подтвердил, и суточная уборка очереди.
"""
from __future__ import annotations

import inspect
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Final, Mapping, Protocol, Sequence

from .actlog import ActionLog
from .errors import KernelError
from .idem import DbIdem

log = logging.getLogger("awgbot.kernel.sched")

_NAME: Final = re.compile(r"([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)")

GRACE_EVERY_S: Final = 120              # на сколько периодический такт вправе опоздать
GRACE_DAILY_S: Final = 3600             # на сколько вправе опоздать суточный

CLEANUP_HOUR: Final = 3                 # уборка — ночью
CLEANUP_JITTER_S: Final = 3600          # и не в одну и ту же минуту каждую ночь

ESCALATE_EVERY_S: Final = 60            # как часто будить очередь событий ради писем по сроку
ESCALATE_JITTER_S: Final = 10           # такты установок — не в одну секунду


class JobError(KernelError):
    """Такт не по договору — отказ регистрации."""

    why = "job"


@dataclass(frozen=True)
class Every:
    """Период: раз в `seconds` секунд."""
    seconds: int


@dataclass(frozen=True)
class Daily:
    """Раз в сутки в `hour`:`minute` по поясу планировщика."""
    hour: int
    minute: int = 0


@dataclass(frozen=True)
class Job:
    """Такт. `name` — «модуль.такт»; `jitter` — случайный сдвиг запуска вперёд,
    секунд (от нуля до `jitter`); `network` — такт ходит в сеть."""
    name: str
    when: Every | Daily
    run: Callable[[], None]
    network: bool = False
    jitter: int = 0


class HasJobs(Protocol):
    def jobs(self) -> Sequence[Job]:
        """Такты модуля."""


class Events(Protocol):
    """Что ядру тактов нужно от очереди событий."""

    def escalate(self) -> int:
        """Письма по срочным событиям, чей срок без подтверждения вышел; сколько ушло."""

    def purge(self) -> int:
        """Уборка событий, которые уже не ждут; сколько убрано."""


class Engine(Protocol):
    """Что ядру нужно от планировщика: поставить функцию по расписанию.
    Расписание — словом (`interval`, `cron`) и именованными аргументами,
    поэтому классы расписаний планировщика ядру не нужны."""

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> Any: ...


def problem(job: Job, module: str | None = None) -> str | None:
    """Чем такт не по договору; `None` — по договору."""
    found = _NAME.fullmatch(job.name)
    if found is None:
        return "имя — «модуль.такт» строчной латиницей"
    if module is not None and found.group(1) != module:
        return f"такт модуля {module} назван чужим именем"
    if not callable(job.run) or inspect.iscoroutinefunction(job.run) or inspect.isgeneratorfunction(job.run):
        return "такт — обычная функция: планировщик исполняет её в потоке"
    if isinstance(job.when, Every):
        if job.when.seconds < 1:
            return "период — не меньше секунды"
        if job.jitter >= job.when.seconds:
            return "сдвиг не меньше периода — запуски наезжали бы друг на друга"
    elif isinstance(job.when, Daily):
        if not (0 <= job.when.hour <= 23 and 0 <= job.when.minute <= 59):
            return "время суток — час 0…23 и минута 0…59"
    else:
        return "расписание — Every или Daily"
    if job.jitter < 0:
        return "сдвиг — не отрицательный"
    if job.network and job.jitter < 1:
        return "сетевой такт без случайного сдвига — строго периодический запрос выглядит маячком"
    return None


def check(job: Job, module: str | None = None) -> None:
    why = problem(job, module)
    if why is not None:
        raise JobError(f"такт {job.name!r}: {why}")


def collect(modules: Mapping[str, HasJobs]) -> tuple[Job, ...]:
    """Такты включённых модулей: `{имя модуля: объект с jobs()}`. Такт не по
    договору, под чужим или повторным именем — `JobError`."""
    out: list[Job] = []
    seen: set[str] = set()
    for module, source in modules.items():
        for job in source.jobs():
            check(job, module)
            if job.name in seen:
                raise JobError(f"такт {job.name!r}: имя уже занято")
            seen.add(job.name)
            out.append(job)
    return tuple(out)


class Sched:
    """Такты в расписании планировщика `engine`."""

    def __init__(self, engine: Engine) -> None:
        self._engine: Final = engine
        self._lock: Final = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._failed: dict[str, int] = {}

    def add(self, job: Job) -> None:
        check(job)
        with self._lock:
            if job.name in self._jobs:
                raise JobError(f"такт {job.name!r}: имя уже занято")
            self._jobs[job.name] = job
        common: dict[str, Any] = {"id": job.name, "name": job.name, "coalesce": True, "max_instances": 1}
        if job.jitter:
            common["jitter"] = job.jitter
        if isinstance(job.when, Every):
            self._engine.add_job(self._guarded(job), "interval", seconds=job.when.seconds,
                                 misfire_grace_time=min(GRACE_EVERY_S, job.when.seconds), **common)
        else:
            self._engine.add_job(self._guarded(job), "cron", hour=job.when.hour, minute=job.when.minute,
                                 misfire_grace_time=GRACE_DAILY_S, **common)

    def add_all(self, jobs: Sequence[Job]) -> None:
        for job in jobs:
            self.add(job)

    def _guarded(self, job: Job) -> Callable[[], None]:
        """Единственное правило сбоя такта."""
        def run() -> None:
            try:
                job.run()
            except Exception:                            # noqa: BLE001 — сбой такта не роняет планировщик
                with self._lock:
                    self._failed[job.name] = self._failed.get(job.name, 0) + 1
                log.exception("такт %s: сбой — следующий запуск по расписанию", job.name)
        return run

    def run_now(self, name: str) -> None:
        """Исполнить такт сейчас, вне расписания, под тем же правилом сбоя."""
        with self._lock:
            job = self._jobs.get(name)
        if job is None:
            raise JobError(f"такт {name!r}: такого нет")
        self._guarded(job)()

    @property
    def names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._jobs)

    def failures(self) -> dict[str, int]:
        """Сколько раз упал каждый такт с начала процесса."""
        with self._lock:
            return dict(self._failed)


def own_jobs(actions: ActionLog, idem: DbIdem, events: Events | None = None, *, days: Callable[[], int],
             batch: int = 500, hour: int = CLEANUP_HOUR) -> tuple[Job, ...]:
    """Свои такты ядра: ночная уборка журнала действий и исходов действий; с очередью событий
    `events` — ещё её такты. Уборки — отдельными тактами: сбой уборки одной таблицы не должен
    оставлять без уборки остальные. `days` — срок журнала действий из настроек, читается при
    каждом запуске: правка настройки вступает без перезапуска.

    Такт писем только будит очередь: сроки, отметку «письмо ушло» и повтор неушедшего письма
    решает она. Письмо — сеть, но такт к ней не привязан: он ходит в базу, а письмо шлёт только
    при вышедшем сроке; сдвиг — чтобы такты установок не шли в одну секунду."""
    def actions_purge() -> None:
        actions.purge(days(), batch=batch)

    def idem_purge() -> None:
        idem.purge(batch=batch)

    jobs = [Job("kernel.actions_purge", Daily(hour), actions_purge, jitter=CLEANUP_JITTER_S),
            Job("kernel.idem_purge", Daily(hour), idem_purge, jitter=CLEANUP_JITTER_S)]
    if events is not None:
        queue = events

        def events_escalate() -> None:
            sent = queue.escalate()
            if sent:
                log.info("такт kernel.events_escalate: писем по неподтверждённым событиям — %d", sent)

        def events_purge() -> None:
            queue.purge()

        jobs += [Job("kernel.events_escalate", Every(ESCALATE_EVERY_S), events_escalate, jitter=ESCALATE_JITTER_S),
                 Job("kernel.events_purge", Daily(hour), events_purge, jitter=CLEANUP_JITTER_S)]
    return tuple(jobs)

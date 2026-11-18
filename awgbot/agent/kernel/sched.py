"""sched.py — договор тактов: чем модуль описывает свою периодическую и разбуженную работу и как
ядро её исполняет.

Такт принадлежит модулю: модуль называет свои такты в `Built.jobs` (`jobs.py` пакета), долгие
задачи — в `Built.tasks`; планировщик только исполняет перечень. Правила — одни на все такты:

- **сбой** — исключение такта планировщик не роняет и расписание не снимает: строка журнала с
  именем такта, счётчик сбоев, следующий запуск — по расписанию. `errors.WriteHeld` в такте —
  не сбой: строка уровня `info` «такт … пропущен: запись удержана», счётчик не трогается;
- **сетевые — с джиттером**: такт с `network=True` без `jitter` не регистрируется; разбуженному
  коммитом сетевому такту сдвиг тоже ставится; таймауты наружу — ≤ 10 с, соединение — 5 с;
- **один запуск за раз**: опоздавшие запуски схлопываются, два запуска одного такта не идут;
  разбуженный во время своего хода — ещё один раз после него;
- **такт-решение и такт-действие** (`acts`): перед запуском планировщик спрашивает порт ядра
  `wiring.Writes`: `decision` пропускается, пока решения базы пишет не этот процесс
  (`here()` ложно); `host` — пока действия над хостом запрещены (`barred()`) либо `here()`
  ложно. Порт не ответил — пропуск («не узнал» — не «можно»); пропуск — строка `debug`;
- **разбудить такт**: для каждого такта, чей `wake` пересекается с
  `Commit.owners` закоммиченной транзакции (или транзакция без владельца), ставится запуск вне
  расписания — не чаще раза в `MIN_WAKE_GAP_S`, поводы за это время схлопываются; коммит вида
  «счётчики» будит только такты с `wake_counters`. Изменение объявленной настройки модуля X
  (записью `settings.set`, записью владельца, правкой файла руками) считается «записью модуля X».
  Свой коммит такт не будит. Имя в `wake` обязано быть ниже модуля такта по порядку слоёв роли
  (иначе — `AssemblyError` регистрации); модуля в роли нет — имя пропускается. Такт с `wake` —
  сверка: собрал желаемое — сравнил — поставил разницу (идемпотентен);
- **расписание из настроек**: `when` — функция над своими объявленными настройками; `rethink` —
  эти настройки: их изменение пересчитывает расписание без перезапуска.

Исполнитель расписания — APScheduler (`Engine`): ядро его не импортирует, получает готовым от
входа процесса. Пояс расписаний — `settings.zone()` (через `Conf` ядра).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Final, Literal, Protocol, Sequence

from awgbot.proto.types import Moment

from .conf import Declared
from .db import Commit

GRACE_EVERY_S: Final = 120              # на сколько периодический такт вправе опоздать (умолчание настройки)
GRACE_DAILY_S: Final = 3600             # на сколько вправе опоздать суточный и реже (умолчание настройки)
MIN_WAKE_GAP_S: Final = 2               # такт, разбуженный коммитом, — не чаще; поводы за это время схлопываются
TASK_PAUSE_S: Final = (1, 60)           # пауза перезапуска долгой задачи: от и до, сдвиг 30 %
TASK_STOP_S: Final = 5                  # сколько остановка процесса ждёт долгую задачу


# ── расписание ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Every:
    """Раз в `seconds` секунд."""
    seconds: int


@dataclass(frozen=True)
class Daily:
    """Раз в сутки в `hour`:`minute` по поясу установки."""
    hour: int
    minute: int = 0


@dataclass(frozen=True)
class Weekly:
    """Раз в неделю: `weekday` 0 — понедельник."""
    weekday: int
    hour: int
    minute: int = 0


@dataclass(frozen=True)
class Monthly:
    """Раз в месяц: `day` 1…28."""
    day: int
    hour: int
    minute: int = 0


@dataclass(frozen=True)
class OnStart:
    """Один раз после старта процесса, через `delay` секунд."""
    delay: int = 0


@dataclass(frozen=True)
class OnDemand:
    """Расписания нет: такт исполняется только по `Timer.wake`, `Timer.after`, `wake` и
    моменту, который вернул его прошлый запуск."""


@dataclass(frozen=True)
class Period:
    """Именованный период планировщика: его настройку объявляет `settings` за ядро. Один —
    `monitor` (`app.scheduler.monitor_minutes`, сдвиг — 20 % периода): такты разных модулей,
    названные этим периодом, идут вместе, в порядке слоёв своих модулей, один за другим в одном
    потоке."""
    name: Literal["monitor"]


When = Every | Daily | Weekly | Monthly | OnStart | OnDemand | Period
Acts = Literal["", "decision", "host"]


@dataclass(frozen=True)
class Job:
    """Такт модуля.

    `name` — «модуль.такт» (модуль — свой). `when` — расписание либо функция, которая считает
    его из своих настроек (`rethink` — какие это настройки). `run` вправе вернуть момент, когда
    такт разбудить вне расписания ещё раз (ближайший срок, который он сам увидел: проба входа,
    повтор догона, ответ шлюза); `None` — не нужно. `wake` — имена нижних модулей: после коммита
    их транзакции (или изменения их настроек) такт будится; `wake_counters` — будит и коммит
    вида «счётчики». `at_start` — первый запуск периодического такта сразу на старте, не
    дожидаясь периода. `network` — ходит в сеть: обязан назвать `jitter`
    (секунд вперёд, от нуля). `late` — опоздавший запуск: `skip` — пропустить, если опоздал
    больше допуска (`app.misfire_grace.*`); `run` — исполнить, когда бы ни дошла очередь
    (месячная копия). `acts` — такт пишет решения (`decision`) или действует над хостом
    (`host`), см. шапку. `roles` — в каких ролях такт есть (пусто — во всех, где модуль
    собран)."""
    name: str
    when: When | Callable[[], When]
    run: Callable[[], Moment | None]
    network: bool = False
    jitter: int = 0
    late: Literal["skip", "run"] = "skip"
    rethink: tuple[Declared[object], ...] = ()
    wake: tuple[str, ...] = ()
    wake_counters: bool = False
    at_start: bool = False
    acts: Acts = ""
    roles: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Task:
    """Долгая задача модуля (слушатель канала, сессия линка, гостевой канал, длинное чтение
    службы хоста): `run(stop)` исполняется в своём потоке от старта до остановки процесса. Вышла
    или упала — строка журнала и перезапуск с растущей паузой (`TASK_PAUSE_S`, сдвиг 30 %);
    остановка процесса ставит `stop` и ждёт задачу до `TASK_STOP_S`. Задача — владелец своих
    сокетов; планировщик о ней не знает. `roles` — как у `Job`."""
    name: str
    run: Callable[[threading.Event], None]
    roles: frozenset[str] = frozenset()


class Timer(Protocol):
    """Что модуль просит у планировщика о своих тактах (имя — только своего модуля, иначе
    `JobError`)."""

    def wake(self, name: str) -> None:
        """Исполнить такт сейчас, вне расписания; уже идёт — после него ещё один раз."""

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        """Исполнить такт один раз через `seconds`; прежний отложенный запуск того же такта
        заменяется."""

    def cancel(self, name: str) -> None:
        """Снять отложенный запуск."""


class JobError(Exception):
    """Такт не по договору — отказ регистрации (имя не «модуль.такт», сетевой без сдвига,
    `wake` не ниже, имя чужого модуля в `Timer`). `why = "job"`."""

    why = "job"


class Engine(Protocol):
    """Исполнитель расписания (APScheduler)."""

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> Any: ...


class Sched(Protocol):
    """Планировщик процесса агента — то, что видит вход процесса (`agent/main.py`)."""

    def add_all(self, jobs: Sequence[Job]) -> None:
        """Зарегистрировать такты модулей роли (проверки шапки)."""

    def tasks(self, tasks: Sequence[Task]) -> None:
        """Зарегистрировать долгие задачи модулей роли."""

    def writes_by(self, writes: Any) -> None:
        """Порт ядра `wiring.Writes` — для тактов с `acts`."""

    def committed(self, commit: Commit) -> None:
        """Подписчик коммита ядра (`Kernel.on_commit`): «разбудить такт». Лёгкий: отметка в
        памяти и толчок потоку планировщика, базы не касается."""

    def setting_changed(self, keys: Sequence[str]) -> None:
        """Наблюдатель настроек и `settings.set`: изменившиеся ключи — пересчёт расписаний
        (`rethink`) и «разбудить такт» владельцев ключей."""

    def timer(self) -> Timer:
        ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


# Свои такты ядра: `kernel.actions_purge`, `kernel.idem_purge`, `kernel.history_purge` (суточные, 03:00 +
# до 3 600 с), `kernel.events_escalate` (60 с + до 10 с; письма по сроку, снятие вышедших по сроку строк),
# `kernel.events_purge` (суточный). Их настройки объявляет `settings` (ядро договоров не импортирует).

__all__ = ["Acts", "Daily", "Engine", "Every", "GRACE_DAILY_S", "GRACE_EVERY_S", "Job", "JobError",
           "MIN_WAKE_GAP_S", "Monthly", "OnDemand", "OnStart", "Period", "Sched", "TASK_PAUSE_S", "TASK_STOP_S",
           "Task", "Timer", "Weekly", "When"]

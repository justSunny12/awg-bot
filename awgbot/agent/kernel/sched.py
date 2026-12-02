"""sched.py — договор тактов: чем модуль описывает свою периодическую и разбуженную работу и как
ядро её исполняет.

Такт принадлежит модулю: модуль называет свои такты в `Built.jobs` (`jobs.py` пакета), долгие
задачи — в `Built.tasks`; планировщик только исполняет перечень. Правила — одни на все такты:

- **сбой** — исключение такта планировщик не роняет и расписание не снимает: строка журнала с именем такта и
  трассой, счётчик сбоев, следующий запуск — по расписанию. У такта без повторяющегося расписания (`OnDemand`,
  `OnStart`) следующего запуска по расписанию нет, а повод, по которому его будили (у `OnStart` — сам старт
  процесса), после сбоя никто не повторит: ему ставится повтор через `FAIL_RETRY_S`, с каждым сбоем подряд вдвое,
  не дольше `FAIL_RETRY_MAX_S` (сетевому — со сдвигом); более ранний стоящий запуск повтор не отодвигает, удачный
  ход счёт подряд обнуляет. Строка `warning` без трассы — когда замок записи не взят (`errors.WriteBusy`) или
  служба хоста не дала итога (`host.unsettled`): это очередь, а не поломка. `errors.WriteHeld` в такте — не сбой:
  строка уровня `info` «такт … пропущен: запись удержана», счётчики не трогаются;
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

import inspect
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Iterable, Any, Callable, Final, Literal, Protocol, Sequence

from awgbot.proto.types import Moment

from .conf import Declared
from .db import Commit
from .errors import WriteBusy
from .host.errors import HostRefused, gone, unsettled

GRACE_EVERY_S: Final = 120              # на сколько периодический такт вправе опоздать (умолчание настройки)
GRACE_DAILY_S: Final = 3600             # на сколько вправе опоздать суточный и реже (умолчание настройки)
MIN_WAKE_GAP_S: Final = 2               # такт, разбуженный коммитом, — не чаще; поводы за это время схлопываются
TASK_PAUSE_S: Final = (1, 60)           # пауза перезапуска долгой задачи: от и до, сдвиг 30 %
TASK_STOP_S: Final = 5                  # сколько остановка процесса ждёт долгую задачу
FAIL_RETRY_S: Final = 60                # повтор такта без расписания после сбоя: первая пауза
FAIL_RETRY_MAX_S: Final = 900           # ... и верхняя (череда сбоев подряд удваивает паузу до неё)

_log = logging.getLogger("awgbot.kernel.sched")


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
    """Один раз после старта процесса, через `delay` секунд; сбой хода — повтор по правилу сбоя, до удачного."""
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
    его из своих настроек (`rethink` — какие это настройки; новое расписание проходит те же
    проверки, что при регистрации, иначе остаётся прежнее). `run` вправе вернуть момент, когда
    такт разбудить вне расписания ещё раз (ближайший срок, который он сам увидел: повтор догона,
    ответ шлюза); `None` — не нужно. Момент — с поясом и по часам ядра; без пояса —
    сбой хода; раньше `MIN_WAKE_GAP_S` от начала хода он не исполняется (и прошедший тоже), а
    стоящий более ранний запуск не отодвигает. `wake` — имена нижних модулей: после коммита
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
    """Долгая задача модуля (слушатель канала, сессия линка, длинное чтение
    службы хоста): `run(stop)` исполняется в своём потоке от старта до остановки процесса. Вышла
    или упала — строка журнала и перезапуск с растущей паузой (`TASK_PAUSE_S`, сдвиг 30 %;
    проработала дольше верхней паузы — снова с нижней); остановка процесса ставит `stop` и ждёт
    задачу до `TASK_STOP_S`. Задача — владелец своих сокетов; планировщик о ней не знает. `roles` —
    как у `Job`. `wake` — побудка на остановку: задача, которая ждёт своего условия, а не `stop`, кончается
    сразу, а не по сроку своего ожидания."""
    name: str
    run: Callable[[threading.Event], None]
    roles: frozenset[str] = frozenset()
    wake: Callable[[], None] | None = None


class Timer(Protocol):
    """Что модуль просит у планировщика о своих тактах. Объект один на процесс (поле
    `Base.timer` у всех модулей одно): чей модуль зовёт, он не знает и сверяет только, что такт с
    таким именем зарегистрирован (`add_all`); нет такого — `JobError`. Что модуль называет только
    свои такты, держит сторож архитектуры, а не планировщик."""

    def wake(self, name: str) -> None:
        """Исполнить такт сейчас, вне расписания; уже идёт — после него ещё один раз."""

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        """Исполнить такт один раз через `seconds`; прежний отложенный запуск того же такта
        заменяется."""

    def cancel(self, name: str) -> None:
        """Снять отложенный запуск."""


class JobError(Exception):
    """Такт не по договору — отказ регистрации (имя не «модуль.такт», сетевой без сдвига, сдвиг
    не меньше периода, расписание не по форме, имя занято) и просьба `Timer` о такте, которого
    нет среди зарегистрированных. `wake`, называющий модуль не ниже, — отказ сборки
    (`wiring.AssemblyError`), а не такта. `why = "job"`."""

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


# ── исполнение ───────────────────────────────────────────────────────────────

log = logging.getLogger("awgbot.kernel.sched")

_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
MONITOR_JITTER: Final = 0.2                 # сдвиг периода `monitor` — доля периода
CLEANUP_HOUR: Final = 3                     # уборки ядра — ночью
CLEANUP_JITTER_S: Final = 3600              # и не в одну и ту же минуту каждую ночь
ESCALATE_EVERY_S: Final = 60                # как часто будить очередь событий ради писем по сроку
ESCALATE_JITTER_S: Final = 10               # такты установок — не в одну секунду
MONITOR_ID: Final = "kernel.monitor"        # одно задание исполнителя на все такты периода `monitor`


def module_of(name: str) -> str:
    """Модуль такта: имя без последнего сегмента («gw.mon.push» → «gw.mon»)."""
    return name.rpartition(".")[0]


def problem(job: Job) -> str | None:
    """Чем такт не по договору; `None` — по договору (расписание-функцию проверяет регистрация)."""
    if _NAME.fullmatch(job.name) is None:
        return "имя — «модуль.такт» строчной латиницей"
    if not callable(job.run) or inspect.iscoroutinefunction(job.run) or inspect.isgeneratorfunction(job.run):
        return "такт — обычная функция: планировщик исполняет её в потоке"
    if job.jitter < 0:
        return "сдвиг — не отрицательный"
    if job.network and job.jitter < 1:
        return "сетевой такт без случайного сдвига — строго периодический запрос выглядит маячком"
    return None


def wake_problem(job: Job, order: Sequence[str]) -> str | None:
    """Чем `wake` такта не по договору при порядке слоёв роли `order`; `None` — по договору. Свой
    модуль — всегда отказ (свой коммит такт не будит); имя модуля, стоящего в роли не ниже модуля
    такта, — отказ; модуля в роли нет — имя пропускается. Отказ — отказ сборки
    (`wiring.AssemblyError`)."""
    module = module_of(job.name)
    if module in job.wake:
        return f"свой коммит такт не будит: {module}"
    if module == "kernel" or module not in order:
        return None
    rank = list(order).index(module)
    above = [w for w in job.wake if w in order and list(order).index(w) >= rank]
    return f"wake называет модуль не ниже: {above[0]}" if above else None


def _when_problem(job: Job, when: When) -> str | None:
    if isinstance(when, Every):
        if when.seconds < 1:
            return "период — не меньше секунды"
        if job.jitter >= when.seconds:
            return "сдвиг не меньше периода — запуски наезжали бы друг на друга"
    elif isinstance(when, (Daily, Weekly, Monthly)):
        if not (0 <= when.hour <= 23 and 0 <= when.minute <= 59):
            return "время суток — час 0…23 и минута 0…59"
        if isinstance(when, Weekly) and not 0 <= when.weekday <= 6:
            return "день недели — 0…6"
        if isinstance(when, Monthly) and not 1 <= when.day <= 28:
            return "день месяца — 1…28"
    elif isinstance(when, OnStart):
        if when.delay < 0:
            return "задержка — не отрицательная"
    elif not isinstance(when, (OnDemand, Period)):
        return "расписание — Every, Daily, Weekly, Monthly, OnStart, OnDemand или Period"
    return None


# ── свои такты ядра ──────────────────────────────────────────────────────────

class _Queue(Protocol):
    def escalate(self) -> int: ...

    def purge(self) -> int: ...


class _Purge(Protocol):
    def purge(self, days: int, *, batch: int = ...) -> object: ...


class _IdemPurge(Protocol):
    def purge(self, *, batch: int = ...) -> int: ...


def own_jobs(actions: _Purge, idem: _IdemPurge, events: _Queue | None = None, *,
             days: Callable[[], int], histories: Callable[[], int] | None = None,
             batch: int = 500, hour: int = CLEANUP_HOUR) -> tuple[Job, ...]:
    """Свои такты ядра: ночная уборка журнала действий, исходов действий и (при `histories`) таблиц
    историй модулей; с очередью событий — письма по сроку и её уборка. Уборки — отдельными тактами:
    сбой уборки одной таблицы не оставляет без уборки остальные. `days` — срок журнала действий из
    настроек, читается при каждом запуске. `histories` — уборка историй (её собирает вход процесса над
    `schema.purge_histories`, `schema.histories` и сроком `app.history.retention_years`): названа — есть
    такт `kernel.history_purge`, нет — такта нет. Такт писем только будит очередь: сроки, отметку
    «письмо ушло» и повтор неушедшего письма решает она. Зовёт вход процесса один раз; ответ — в
    `add_all` вместе с тактами модулей."""
    def actions_purge() -> None:
        actions.purge(days(), batch=batch)

    def idem_purge() -> None:
        idem.purge(batch=batch)

    jobs = [Job("kernel.actions_purge", Daily(hour), _none(actions_purge), jitter=CLEANUP_JITTER_S),
            Job("kernel.idem_purge", Daily(hour), _none(idem_purge), jitter=CLEANUP_JITTER_S)]
    if histories is not None:
        purge_histories = histories
        jobs.append(Job("kernel.history_purge", Daily(hour), _none(lambda: purge_histories()),
                        jitter=CLEANUP_JITTER_S))
    if events is not None:
        queue = events

        def events_escalate() -> None:
            sent = queue.escalate()
            if sent:
                log.info("такт kernel.events_escalate: писем по неподтверждённым событиям — %d", sent)

        jobs += [Job("kernel.events_escalate", Every(ESCALATE_EVERY_S), _none(events_escalate),
                     jitter=ESCALATE_JITTER_S),
                 Job("kernel.events_purge", Daily(hour), _none(lambda: queue.purge()), jitter=CLEANUP_JITTER_S)]
    return tuple(jobs)


def _none(fn: Callable[[], object]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


# ── пропуск запуска исполнителем ─────────────────────────────────────────────

# дословно строка APScheduler 3.x (BaseScheduler._process_jobs); сверяет тест
SKIP_FMT: Final = 'Execution of job "%s" skipped: maximum number of running instances reached (%d)'
SKIP_EVERY_S: Final = 60.0


class SkipLog:
    """Журнал исполнителя расписания: пропуск запуска, пока прошлый ещё идёт, — строкой не чаще раза
    в минуту на задание с числом пропусков, а не строкой на каждый пропуск (задание с тактом в 3 с,
    застрявшее на медленном DNS, иначе давало строку каждые 3 с). Прочие строки — журналу `base` как
    есть. Вход процесса отдаёт его исполнителю журналом и слушателем «запуск принят» (`submitted`)."""

    def __init__(self, base: logging.Logger, *, every: float = SKIP_EVERY_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._base, self._every, self._clock = base, float(every), clock
        self._seen: dict[str, list[Any]] = {}        # задание → [имя, момент последней строки, пропусков после неё]

    def warning(self, msg: object, *args: Any, **kwargs: Any) -> None:
        if msg == SKIP_FMT and args:
            self._skip(args[0])
            return
        self._base.warning(msg, *args, **kwargs)

    def _skip(self, job: Any) -> None:
        key = str(getattr(job, "id", "") or job)
        now = self._clock()
        seen = self._seen.get(key)
        if seen is None:
            name = str(getattr(job, "name", "") or key)
            self._seen[key] = [name, now, 0]
            log.warning("задание %s пропущено: прошлый запуск ещё идёт", name)
            return
        seen[2] += 1
        if now - seen[1] >= self._every:
            log.warning("задание %s: прошлый запуск ещё идёт — пропусков за %d с: %d", seen[0], int(now - seen[1]),
                        seen[2])
            seen[1], seen[2] = now, 0

    def submitted(self, event: Any) -> None:
        """Слушатель «запуск принят исполнителем»: пропуски этого задания кончились."""
        seen = self._seen.pop(str(getattr(event, "job_id", "") or ""), None)
        if seen and seen[2]:
            log.warning("задание %s: прошлый запуск закончился — пропусков за %d с: %d",
                        seen[0], int(self._clock() - seen[1]), seen[2])

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


def wake_tasks(tasks: Iterable[Task]) -> None:
    """Побудки задач на остановку (`Task.wake`); отказ одной — строка журнала, остальные будятся."""
    for task in tasks:
        if task.wake is not None:
            try:
                task.wake()
            except Exception:                            # noqa: BLE001 — побудка одной задачи не держит остановку
                _log.exception("задача %s: побудка на остановку не прошла", task.name)


class _Timer:
    """`Timer` модулям: просьбы о своих тактах."""

    def __init__(self, sched: "Scheduler") -> None:
        self._sched: Final = sched

    def wake(self, name: str) -> None:
        self._sched._check_name(name)
        self._sched._defer(name, 0.0, replace=False)

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        self._sched._check_name(name)
        self._sched._defer(name, float(max(0, seconds)), max(0, jitter))

    def cancel(self, name: str) -> None:
        self._sched._check_name(name)
        with self._sched._cond:
            self._sched._due.pop(name, None)


# исполнение `Sched` — после форм выше: оно берёт их отсюда
def _calm(e: BaseException) -> str:
    """Причина сбоя, которая не поломка кода, — словами для строки без трассы; иначе пусто."""
    if isinstance(e, WriteBusy):
        return str(e)
    if isinstance(e, HostRefused) and unsettled(e.refusal):
        return f"служба хоста не дала итога ({e})"
    return ""


def job_failed(name: str, when: object, fails: int, e: BaseException) -> float | None:
    """Строка журнала об упавшем ходе такта (зовётся из обработчика исключения `e`); ответ — через сколько секунд
    повторить ход, `None` — не повторять: такт с расписанием ждёт его. Такт без расписания (и такт старта: его
    повод — сам старт) будят поводы (коммит нижнего, просьба модуля, момент прошлого хода), и упавший ход их съел:
    без повтора такт ждал бы следующего повода, которого может не быть до перезапуска процесса. `fails` — сбоев
    подряд вместе с этим: пауза удваивается с каждым, чтобы стойкая поломка не крутила такт впустую. Строка — с
    трассой; замок записи не взят (`WriteBusy`) или служба хоста не дала итога (`unsettled`) — `warning` без неё."""
    calm = _calm(e)
    if not isinstance(when, (OnDemand, OnStart)):
        if calm:
            _log.warning("такт %s: %s — следующий запуск по расписанию", name, calm)
        else:
            _log.exception("такт %s: сбой — следующий запуск по расписанию", name)
        return None
    pause = min(FAIL_RETRY_MAX_S, FAIL_RETRY_S * 2 ** min(fails - 1, 16))
    if calm:
        _log.warning("такт %s: %s — повтор через %d с", name, calm, pause)
    else:
        _log.exception("такт %s: сбой — повтор через %d с", name, pause)
    return float(pause)


def task_failed(name: str, e: BaseException, pause: float, away: bool) -> bool:
    """Строка журнала об упавшей долгой задаче; ответ — сказана ли пропажа службы хоста. Служба хоста пропала
    (отказ транспорта: перезапуск, падение) — это не сбой задачи: строка одна на пропажу, без трассы; `away` —
    пропажа уже сказана (задача, прожившая дольше своей паузы, его сбрасывает: это уже новая пропажа). Иной
    отказ — и отказ живой службы хоста тоже — строка с трассой; кроме замка записи (`WriteBusy`): строка без трассы."""
    if isinstance(e, WriteBusy):
        _log.warning("задача %s: %s — перезапуск через %.0f с", name, e, pause)
        return False
    if not (isinstance(e, HostRefused) and gone(e.refusal)):
        _log.error("задача %s упала — перезапуск через %.0f с", name, pause, exc_info=e)
        return False
    if not away:
        _log.warning("задача %s: служба хоста не отвечает — жду", name)
    return True



from .schedrun import Scheduler  # noqa: E402


__all__ = ["Acts", "Daily", "Engine", "Every", "FAIL_RETRY_MAX_S", "FAIL_RETRY_S", "GRACE_DAILY_S", "GRACE_EVERY_S",
           "Job", "JobError", "job_failed", "MIN_WAKE_GAP_S", "Monthly", "OnDemand", "OnStart", "Period", "Sched", "Scheduler", "SkipLog",
           "TASK_PAUSE_S", "TASK_STOP_S", "Task", "task_failed", "Timer", "Weekly", "When", "module_of", "own_jobs", "problem",
           "wake_problem", "wake_tasks"]

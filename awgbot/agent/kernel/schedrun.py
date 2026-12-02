"""schedrun.py — исполнение договора тактов (`sched.Sched`): расписание в исполнителе, запуски вне
расписания своим потоком, правило сбоя, «разбудить такт», долгие задачи.

Правила — шапка `sched.py`. Здесь — как они исполняются: такт стоит в исполнителе расписания
(APScheduler) заданием со своим именем; запуск вне расписания (`Timer.wake`, `Timer.after`, момент,
который вернул прошлый запуск, коммит нижнего модуля, правка его настройки) ставит поток планировщика
— по сроку, каждый своим потоком; оба пути идут через один затвор такта: два запуска одного такта
не идут, разбуженный во время хода исполняется ещё раз после него.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import replace
from datetime import datetime
from typing import Any, Callable, Final, Mapping, Sequence

from .clock import Clock
from .conf import Conf, Declared
from .db import COUNTERS, Commit
from .errors import WriteHeld
from .host.client import Flight
from .sched import (GRACE_DAILY_S, GRACE_EVERY_S, MIN_WAKE_GAP_S, MONITOR_ID, MONITOR_JITTER, TASK_PAUSE_S,
                    TASK_STOP_S, _NAME, Daily, Engine, Every, Job, JobError, Monthly, OnDemand, OnStart, Period, Task,
                    Timer, Weekly, When, _Timer, _when_problem, job_failed, module_of, problem, task_failed,
                    wake_problem, wake_tasks)

log = logging.getLogger("awgbot.kernel.sched")


_ENGINE_KINDS: Final = (Every, Daily, Weekly, Monthly)     # расписания, которые стоят заданием исполнителя


class _Slot:
    """Такт в планировщике: один запуск за раз, разбуженный во время хода — ещё раз после него."""

    def __init__(self, job: Job, when: When) -> None:
        self.job: Final = job
        self.lock: Final = threading.Lock()
        self.running = False
        self.again = False
        self.started = float("-inf")             # момент последнего запуска (монотонный); не было — давно
        self.fails = 0                           # сбоев подряд: от него пауза повтора такта без расписания
        self.when: When = when                   # расписание, которое сейчас стоит
        # период при регистрации: пересчёт по настройке держит сдвиг той же доли периода
        self.every: Final = when.seconds if isinstance(when, Every) else 0


class Scheduler:
    """Планировщик процесса агента — исполнение `sched.Sched`; один на процесс, его создаёт вход
    процесса (`agent/main.py`) и отдаёт модулям `timer()` (поле `Base.timer`).

    Что обещано создающему:
    - `engine` — исполнитель расписания (APScheduler): его создаёт и передаёт вход процесса, ядро
      его не импортирует; `conf` — настройки процесса (чтение объявлений ниже);
    - `grace_every`, `grace_cron`, `monitor` — объявления настроек планировщика (их объявляет
      `settings` за ядро: `app.misfire_grace.interval_seconds`, `app.misfire_grace.cron_seconds`,
      `app.scheduler.monitor_minutes`): допуск опоздания периодического и суточного такта (у такта
      `late="run"` допуска нет) и период `monitor`. Читаются при постановке расписания; не названы
      или не читаются — умолчания `GRACE_EVERY_S`, `GRACE_DAILY_S` и 3 минуты;
    - `role` — роль процесса: такт и задача с `roles`, где её нет, не регистрируются (пусто — все);
    - `monotonic` — часы сроков запусков вне расписания (тестам — свои; по ним же схлопываются
      поводы «разбудить такт»);
    - `clock` — часы ядра: по ним момент, который вернул ход такта, переводится в срок (не названы —
      настоящие);
    - `flight` — начатая работа процесса (`kernel.host.Flight`, та же, что у клиента службы хоста): ход такта и
      долгая задача идут работой, и остановка процесса их ждёт; после `stop` ход не начинается.

    Порядок вызовов входа процесса: `layers`, `key_owners` — до `add_all`; `writes_by` — до
    `start`; подписка `committed` на коммиты ядра и `setting_changed` на правки настроек — после
    `add_all`."""

    def __init__(self, engine: Engine, conf: Conf, *, grace_every: Declared[int] | None = None,
                 grace_cron: Declared[int] | None = None, monitor: Declared[int] | None = None,
                 role: str = "", monotonic: Callable[[], float] = time.monotonic,
                 clock: Clock | None = None, flight: Flight | None = None) -> None:
        self._mono: Final = monotonic
        self._clock: Final = clock if clock is not None else Clock()
        self._engine: Final = engine
        self._conf: Final = conf
        self._decl: Final = (grace_every, grace_cron, monitor)
        self._lock: Final = threading.Lock()
        self._cond: Final = threading.Condition(self._lock)
        self._slots: dict[str, _Slot] = {}
        self._failed: dict[str, int] = {}
        self._order: tuple[str, ...] = ()
        self._key_owner: dict[str, str] = {}
        self._writes: Any = None
        self._due: dict[str, float] = {}          # такт → когда исполнить вне расписания (монотонно)
        self._tasks: list[Task] = []
        self._threads: list[threading.Thread] = []
        self._ticks: set[threading.Thread] = set()     # идущие запуски вне расписания: остановка их ждёт
        self._stop: Final = threading.Event()
        self._started = False
        self._role: Final = role
        self._flight: Final = flight if flight is not None else Flight()

    # ── регистрация ──────────────────────────────────────────────────────────

    def layers(self, modules: Sequence[str]) -> None:
        """Модули роли в порядке слоёв (`roles.ORDER[role]`): по нему сверяется `wake` при
        регистрации (имя — ниже модуля такта, иначе `AssemblyError`) и идут такты периода
        `monitor` (по слоям своих модулей). Зовёт вход процесса до `add_all`; не позван — `wake`
        сверяется только на свой модуль, а такты `monitor` идут в порядке регистрации."""
        self._order = tuple(modules)

    def key_owners(self, owners: Mapping[str, str]) -> None:
        """Ключ объявленной настройки → модуль-владелец (по `SETTINGS` модулей роли; ключи ядра —
        модуль `settings`). Правка ключа (`setting_changed`) будит такты, назвавшие владельца в
        `wake`, как коммит владельца; ключ без владельца в перечне никого не будит. Зовёт вход
        процесса до `add_all`; повторный вызов заменяет перечень."""
        self._key_owner = dict(owners)

    def add_all(self, jobs: Sequence[Job]) -> None:
        for job in jobs:
            self._add(job)

    def _add(self, job: Job) -> None:
        if job.roles and self._role and self._role not in job.roles:
            return
        why = problem(job)
        when = self._when(job)
        why = why or _when_problem(job, when)
        if why is not None:
            raise JobError(f"такт {job.name!r}: {why}")
        wrong = wake_problem(job, self._order)
        if wrong is not None:
            from .wiring import AssemblyError             # wiring импортирует sched: ленивый импорт
            raise AssemblyError(f"такт {job.name!r}: {wrong}")
        with self._lock:
            if job.name in self._slots:
                raise JobError(f"такт {job.name!r}: имя уже занято")
            self._slots[job.name] = _Slot(job, when)
        self._schedule(job, when)

    def _when(self, job: Job) -> When:
        when = job.when
        if callable(when) and not isinstance(when, (Every, Daily, Weekly, Monthly, OnStart, OnDemand, Period)):
            return when()
        return when

    def _grace(self, i: int, default: int) -> int:
        decl = self._decl[i]
        try:
            return int(self._conf.get(decl)) if decl is not None else default
        except Exception:                                # noqa: BLE001 — настройка не читается: умолчание
            return default

    def _schedule(self, job: Job, when: When, *, monitor: bool = True) -> None:
        """Поставить расписание такта в исполнитель (повторно — заменить); `monitor=False` — без периода."""
        common: dict[str, Any] = {"id": job.name, "name": job.name, "coalesce": True, "max_instances": 1,
                                  "replace_existing": True}
        if job.jitter:
            common["jitter"] = job.jitter
        late_every = None if job.late == "run" else self._grace(0, GRACE_EVERY_S)
        late_cron = None if job.late == "run" else self._grace(1, GRACE_DAILY_S)
        fire = self._fire(job.name)
        if isinstance(when, Every):
            grace = None if late_every is None else min(late_every, when.seconds)
            self._engine.add_job(fire, "interval", seconds=when.seconds, misfire_grace_time=grace, **common)
        elif isinstance(when, Daily):
            self._engine.add_job(fire, "cron", hour=when.hour, minute=when.minute, misfire_grace_time=late_cron,
                                 **common)
        elif isinstance(when, Weekly):
            self._engine.add_job(fire, "cron", day_of_week=when.weekday, hour=when.hour, minute=when.minute,
                                 misfire_grace_time=late_cron, **common)
        elif isinstance(when, Monthly):
            self._engine.add_job(fire, "cron", day=when.day, hour=when.hour, minute=when.minute,
                                 misfire_grace_time=late_cron, **common)
        elif isinstance(when, Period) and monitor:
            self._monitor_job()

    def _monitor_job(self) -> None:
        minutes = max(1, self._grace(2, 3))
        period = minutes * 60
        self._engine.add_job(self._monitor, "interval", seconds=period, jitter=max(1, int(period * MONITOR_JITTER)),
                             misfire_grace_time=min(period, self._grace(0, GRACE_EVERY_S)), id=MONITOR_ID,
                             name=MONITOR_ID, coalesce=True, max_instances=1, replace_existing=True)

    def _monitor(self) -> None:
        """Такты периода `monitor` — в порядке слоёв своих модулей, один за другим."""
        with self._lock:
            slots = [s for s in self._slots.values() if isinstance(self._when(s.job), Period)]
        rank = {m: i for i, m in enumerate(self._order)}
        for slot in sorted(slots, key=lambda s: rank.get(module_of(s.job.name), len(rank))):
            self._run(slot)

    def tasks(self, tasks: Sequence[Task]) -> None:
        for task in tasks:
            if _NAME.fullmatch(task.name) is None:
                raise JobError(f"задача {task.name!r}: имя — «модуль.задача»")
        self._tasks += list(tasks)

    def writes_by(self, writes: Any) -> None:
        self._writes = writes

    # ── запуск ───────────────────────────────────────────────────────────────

    def _fire(self, name: str) -> Callable[[], None]:
        def fire() -> None:
            with self._lock:
                slot = self._slots.get(name)
            if slot is not None:
                self._run(slot)
        return fire

    def _allowed(self, job: Job) -> bool:
        """Такт-решение и такт-действие: порт `Writes` разрешил; не ответил — «не узнал», пропуск."""
        if not job.acts:
            return True
        try:
            if self._writes is None:
                raise LookupError("порт Writes не привязан")
            here = bool(self._writes.here())
            barred = bool(self._writes.barred()) if job.acts == "host" else False
        except Exception as e:                           # noqa: BLE001 — «не узнал» — не «можно»
            log.debug("такт %s пропущен: положение сервера не прочитано (%s)", job.name, e)
            return False
        if not here or barred:
            log.debug("такт %s пропущен: %s", job.name, "решения пишет не этот процесс" if not here
                      else "действия над хостом запрещены")
            return False
        return True

    def _run(self, slot: _Slot) -> None:
        """Единственное правило сбоя такта; один запуск за раз. Ход — работа процесса: признак остановки сверяется
        внутри работы — ожидание остановки не разминётся с ходом, что начался между ними."""
        with slot.lock:
            if slot.running:
                slot.again = True
                return
            slot.running = True
        try:
            with self._flight.work():
                while not self._stop.is_set():
                    slot.again = False
                    slot.started = self._mono()
                    self._once(slot)
                    with slot.lock:
                        if not slot.again:
                            slot.running = False
                            return
            with slot.lock:
                slot.running = False
        except BaseException:
            with slot.lock:
                slot.running = False
            raise

    def _once(self, slot: _Slot) -> None:
        job = slot.job
        if not self._allowed(job):
            return
        try:
            nxt = job.run()
            delay = self._delay(job, nxt)
        except WriteHeld:
            log.info("такт %s пропущен: запись удержана", job.name)
            return
        except Exception as e:                           # noqa: BLE001 — сбой такта не роняет планировщик
            with self._lock:
                self._failed[job.name] = self._failed.get(job.name, 0) + 1
            slot.fails += 1                              # ходы такта не идут вместе (`_run`): замок не нужен
            pause = job_failed(job.name, slot.when, slot.fails, e)
            if pause is not None and not self._stop.is_set():     # останавливающемуся повтор некому исполнить
                self._defer(job.name, pause, job.jitter if job.network else 0, replace=False)
            return
        slot.fails = 0
        if delay is None:
            return
        # Срок в прошлом (ход не справился с тем, что увидел) — не раньше промежутка от начала хода: иначе
        # каждый ход возвращал бы тот же прошедший момент и такт шёл бы без паузы. Стоящий более ранний
        # запуск (повод от коммита нижнего во время хода) момент не отодвигает — берётся меньший срок.
        gap = slot.started + MIN_WAKE_GAP_S - self._mono()
        self._defer(job.name, max(0.0, delay, gap), job.jitter if job.network else 0, replace=False)

    def _delay(self, job: Job, nxt: object) -> float | None:
        """Через сколько секунд по часам ядра наступит момент, который вернул ход (`None` — не вернул или
        вернул не момент). Момент без пояса с «сейчас» не сравнить — `TypeError`: это сбой хода."""
        if not nxt:
            return None
        try:
            at = datetime.fromisoformat(str(nxt))
        except ValueError:
            log.error("такт %s вернул не момент: %r", job.name, nxt)
            return None
        return (at - self._clock.now()).total_seconds()

    # ── вне расписания ───────────────────────────────────────────────────────

    def _defer(self, name: str, seconds: float, jitter: int = 0, *, replace: bool = True) -> None:
        due = self._mono() + seconds + (random.uniform(0, jitter) if jitter > 0 else 0.0)
        with self._cond:
            have = self._due.get(name)
            self._due[name] = due if replace or have is None else min(have, due)
            self._cond.notify_all()

    def _check_name(self, name: str) -> None:
        with self._lock:
            known = name in self._slots
        if not known:
            raise JobError(f"такт {name!r}: такого нет")

    def timer(self) -> Timer:
        return _Timer(self)                              # `sched._Timer`: просьбы модулей о своих тактах

    def committed(self, commit: Commit) -> None:
        for slot in self._listed():
            job = slot.job
            if not job.wake or (commit.kind == COUNTERS and not job.wake_counters):
                continue
            if commit.owners and not set(job.wake) & commit.owners:
                continue
            self._poke(slot)

    def setting_changed(self, keys: Sequence[str]) -> None:
        changed = set(keys)
        owners = {self._key_owner[k] for k in changed if k in self._key_owner}
        for slot in self._listed():
            job = slot.job
            if job.rethink and changed & {d.key for d in job.rethink}:
                try:
                    self._rethink(slot)
                except Exception:                        # noqa: BLE001 — прежнее расписание остаётся
                    log.exception("такт %s: расписание по новой настройке не поставлено", job.name)
            if set(job.wake) & owners:
                self._poke(slot)
        if self._decl[2] is not None and self._decl[2].key in changed:
            self._monitor_job()

    def _rethink(self, slot: _Slot, *, start: bool = False) -> None:
        """Расписание по нынешним настройкам — той же проверкой, что при регистрации; отказ — прежнее
        остаётся (`start` — пересчёт старта: без строки журнала, период `monitor` ставит он сам). Сдвиг периодического такта, который новый период не вмещает, — та же доля нового
        периода, что была у сдвига при регистрации. Вид сменился — прежнее задание исполнителя снято."""
        job, when = slot.job, self._when(slot.job)
        if isinstance(when, Every) and slot.every and job.jitter >= when.seconds:
            share = job.jitter * when.seconds // slot.every
            job = replace(job, jitter=max(1, share) if job.network else share)
        why = _when_problem(job, when)
        if why is not None:
            log.error("такт %s: расписание по новой настройке не по договору (%s) — прежнее остаётся",
                      job.name, why)
            return
        if isinstance(slot.when, _ENGINE_KINDS) and not isinstance(when, _ENGINE_KINDS):
            drop = getattr(self._engine, "remove_job", None)
            if callable(drop):
                drop(job.name)
        slot.when = when
        self._schedule(job, when, monitor=not start)
        if not start:
            log.info("расписание такта %s пересчитано по настройке", job.name)

    def _poke(self, slot: _Slot) -> None:
        """Разбудить такт: не чаще раза в `MIN_WAKE_GAP_S`; поводы за это время схлопываются."""
        gap = max(0.0, slot.started + MIN_WAKE_GAP_S - self._mono())
        self._defer(slot.job.name, gap, slot.job.jitter if slot.job.network else 0, replace=False)

    def _loop(self) -> None:
        """Поток планировщика: исполняет запуски вне расписания, каждый — своим потоком."""
        while not self._stop.is_set():
            with self._cond:
                now = self._mono()
                ready = [n for n, at in self._due.items() if at <= now]
                for n in ready:
                    del self._due[n]
                if not ready:
                    wait = min(self._due.values(), default=now + 60) - now
                    self._cond.wait(timeout=max(0.05, min(wait, 60)))
                    continue
            for name in ready:
                thread = threading.Thread(target=self._tick, args=(name,), name=f"tick:{name}", daemon=True)
                with self._lock:
                    self._ticks.add(thread)
                thread.start()

    def _tick(self, name: str) -> None:
        try:
            self._fire(name)()
        finally:
            with self._lock:
                self._ticks.discard(threading.current_thread())

    # ── долгие задачи ────────────────────────────────────────────────────────

    def _task(self, task: Task) -> None:
        pause = float(TASK_PAUSE_S[0])
        away = False                                     # пропажа службы хоста уже сказана
        while not self._stop.is_set():
            began = self._mono()
            try:
                with self._flight.work():
                    task.run(self._stop)
                if self._stop.is_set():
                    return
                pause, away = self._task_pause(pause, began), False
                log.warning("задача %s вышла — перезапуск через %.0f с", task.name, pause)
            except Exception as e:                       # noqa: BLE001 — задача перезапускается
                away = away and self._mono() - began <= pause   # прожила дольше паузы: пропажа, если она, — новая
                pause = self._task_pause(pause, began)
                away = task_failed(task.name, e, pause, away)
            if self._stop.wait(pause * random.uniform(0.7, 1.3)):
                return
            pause = min(float(TASK_PAUSE_S[1]), pause * 2)

    def _task_pause(self, pause: float, began: float) -> float:
        """Задача проработала дольше верхней паузы — её выход не звено череды сбоев: пауза снова с нижней."""
        return float(TASK_PAUSE_S[0]) if self._mono() - began > TASK_PAUSE_S[1] else pause

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        if not getattr(self._engine, "running", False):
            self._settle()
        loop = threading.Thread(target=self._loop, name="kernel.sched", daemon=True)
        loop.start()
        self._threads.append(loop)
        for task in self._tasks:
            if task.roles and self._role and self._role not in task.roles:
                continue
            thread = threading.Thread(target=self._task, args=(task,), name=f"task:{task.name}", daemon=True)
            thread.start()
            self._threads.append(thread)
        for slot in self._listed():
            when = self._when(slot.job)
            if isinstance(when, OnStart):
                self._defer(slot.job.name, when.delay, slot.job.jitter if slot.job.network else 0)
            elif slot.job.at_start and isinstance(when, (Every, Period)):
                self._defer(slot.job.name, 0.0, slot.job.jitter if slot.job.network else 0)
        begin = getattr(self._engine, "start", None)
        if callable(begin) and not getattr(self._engine, "running", False):
            begin()

    def _settle(self) -> None:
        """Расписания по настройкам на момент старта: такты регистрируются до первой сверки настроек, по
        умолчаниям, а сверка исполнителю не сообщает — настройка из файла не действовала бы до первой правки."""
        for slot in self._listed():
            try:
                self._rethink(slot, start=True)
            except Exception:                            # noqa: BLE001 — остаётся расписание по умолчаниям
                log.exception("такт %s: расписание по настройкам не поставлено", slot.job.name)
        if any(isinstance(s.when, Period) for s in self._listed()):
            self._monitor_job()

    def _listed(self) -> list[_Slot]:
        with self._lock:
            return list(self._slots.values())

    def stop(self, limit: float = TASK_STOP_S) -> None:
        """Остановить и ждать задач, идущих ходов и исполнителя — вместе не дольше `limit` (умолчание —
        `TASK_STOP_S`; вход процесса даёт меньше, если до конца остановки осталось меньше)."""
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        wake_tasks(self._tasks)
        deadline = time.monotonic() + limit
        with self._lock:
            waits = self._threads + list(self._ticks)
        end = getattr(self._engine, "shutdown", None)
        if callable(end) and getattr(self._engine, "running", False):   # его ожидание ходов предела не знает
            waits.append(threading.Thread(target=end, kwargs={"wait": True}, name="kernel.sched.end", daemon=True))
            waits[-1].start()
        for thread in waits:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))

    # ── для самопроверки ─────────────────────────────────────────────────────

    @property
    def names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._slots)

    def due(self) -> dict[str, float]:
        """Запуски вне расписания, которые ждут своего срока: такт → секунд до запуска (0 — уже
        пора, ждёт потока планировщика)."""
        now = self._mono()
        with self._cond:
            return {name: max(0.0, at - now) for name, at in self._due.items()}

    def failures(self) -> dict[str, int]:
        """Сколько раз упал каждый такт с начала процесса."""
        with self._lock:
            return dict(self._failed)

    def run_now(self, name: str) -> None:
        """Исполнить такт сейчас в этом потоке, под теми же правилами (сбой, один запуск, `Writes`)."""
        with self._lock:
            slot = self._slots.get(name)
        if slot is None:
            raise JobError(f"такт {name!r}: такого нет")
        self._run(slot)


__all__ = ["Scheduler"]

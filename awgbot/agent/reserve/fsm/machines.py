"""machines.py — движок автоматов резерва (`engine.Engine`): переход одной транзакцией, очередь действий после
фиксации, сроки с признаком загрузки хоста, журнал переходов.

Переход (`send`): под замком записи с первой строки читается строка автомата, собирается снимок фактов, по таблице
ищется первая строка с подходящим местом, событием и истинной охраной; её итог пишется целиком — новая строка
(номер перехода растёт на единицу, момент входа ставит движок при смене места), действия в очередь, события
каталога, роль журнала, события соседям тем же шагом, строка журнала переходов. Строки нет — «не мой переход»:
ничего не записано. Исключение на любом шаге — откат всего. Два потока с одним событием: второй ждёт замок,
перечитывает строку и своего перехода не находит.

Действия исполняются после фиксации, не меньше одного раза, по ключу `автомат:эпизод:переход:номер`. У автомата
исполняется одно действие за раз, по порядку постановки; исход — событие тому же автомату, записанное одной
фиксацией с отметкой «исполнено» (повтор исхода второй раз автомату не идёт). Исхода нет — действие ждёт повтора
с растущей паузой (по монотонным часам, память процесса). Автомат сменил место — его ждущие действия прежних
переходов сняты; перезапуск посреди исполнения — действие ждёт снова.

Срок (`Due`) той же загрузки хоста наступает по монотонным часам — событием `due`; прыжок часов хоста его не
двигает. Срок другой загрузки: автомату один раз идёт `host_rebooted` с прежним моментом, таблица решает; срок,
оставшийся после этого с чужой загрузкой, движок переставляет на нынешнюю по его моменту.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
import typing
from concurrent import futures
from dataclasses import replace
from typing import Callable, Final, TypeVar, cast

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.reserve.fsm import store
from awgbot.agent.reserve.fsm.engine import Outcome, Store
from awgbot.agent.reserve.fsm.table import Due, Event, JrnRoleAfter, MachineKey, MachineSpec, Next, Row, Transition

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"                 # рамка записи переходов
CASCADE_MAX: Final = 16                  # событий соседям одной цепочкой
RETRY_BASE_S: Final = 5                  # повтор действия без исхода: 5·2ⁿ с, не больше RETRY_MAX_S
RETRY_MAX_S: Final = 60
DRAIN_ROUNDS: Final = 64                 # кругов очереди за один такт при исполнении в потоке такта
CLOSED_KEEP: Final = 500                 # закрытых действий в очереди
# события, которые шлёт сам движок (в перечень событий автомата не входят)
AGENT_STARTED: Final = "agent_started"
HOST_REBOOTED: Final = "host_rebooted"
DUE: Final = "due"
UNPAIR: Final = "unpair"
ENGINE_EVENTS: Final = frozenset({AGENT_STARTED, HOST_REBOOTED, DUE, UNPAIR})

V = TypeVar("V")
JournalWrite = Callable[[sqlite3.Cursor, JrnRoleAfter, str], None]
Run = Callable[[object, str], "Outcome | None"]


class TableError(Exception):
    """Автомат или его таблица собраны неверно (ошибка сборки, не хода)."""


def _matches(src: tuple[str, ...], row: Row) -> bool:
    if not src:
        return True
    here = store.spot(row.state, row.step)
    return any(s == here or s == row.state for s in src)


class Machines:
    def __init__(self, kernel: Kernel, clock: Clock, events: Emitter, boot: Callable[[], str], *,
                 monotonic: Callable[[], float] = time.monotonic, pool: futures.Executor | None = None,
                 kick: Callable[[], None] | None = None,
                 wake_in: Callable[[float], None] | None = None) -> None:
        """`boot` — идентификатор нынешней загрузки хоста (`health.boot().id`; отказ — исключение: сроки в этот
        такт не судятся). `pool` — где исполнять действия (нет — в потоке такта, по одному). `kick` — «в очереди
        появилось действие» после фиксации перехода: модуль будит свой такт. `wake_in` — «разбуди мой такт через
        столько секунд»: после фиксации перехода, сменившего срок строки, и в конце такта движок называет время до
        ближайшего ещё не наступившего срока строк нынешней загрузки (модуль ставит разовый запуск такта —
        `Timer.after`, целые секунды вверх); без него срок замечает очередной такт."""
        self._kernel: Final = kernel
        self._clock: Final = clock
        self._events: Final = events
        self._boot_read: Final = boot
        self._monotonic: Final = monotonic
        self._pool: Final = pool
        self._kick: Final = kick
        self._wake_in: Final = wake_in
        self._specs: dict[MachineKey, MachineSpec[object]] = {}
        self._stores: dict[MachineKey, Store] = {}
        self._views: dict[type, tuple[MachineKey, Callable[[Row], object]]] = {}
        self._runs: dict[type, Run] = {}
        self._journal: JournalWrite | None = None
        self._hold: dict[str, float] = {}                 # ключ действия → не раньше (монотонные часы)
        self._boot: str | None = None
        self._lock: Final = threading.Lock()

    # ── сборка ───────────────────────────────────────────────────────────────
    def register(self, spec: MachineSpec[object], *, store: Store | None = None,
                 view: Callable[[Row], object] | None = None) -> None:
        if spec.key in self._specs:
            raise TableError(f"{spec.key}: автомат уже зарегистрирован")
        seen: set[str] = set()
        for t in spec.table:
            if t.id in seen:
                raise TableError(f"{spec.key}: строка {t.id} повторяется")
            seen.add(t.id)
            if t.event not in spec.events and t.event not in ENGINE_EVENTS:
                raise TableError(f"{spec.key}: строка {t.id} — событие {t.event!r} вне перечня автомата")
            for s in t.src:
                if s.partition("/")[0] not in spec.states:
                    raise TableError(f"{spec.key}: строка {t.id} — состояние {s!r} вне перечня автомата")
        first = spec.initial()
        if first.machine != spec.key or first.state not in spec.states or not isinstance(first.data, spec.data):
            raise TableError(f"{spec.key}: начальная строка не по форме автомата")
        self._specs[spec.key] = spec
        self._stores[spec.key] = store if store is not None else _ROWS
        if view is not None:
            kind = typing.get_type_hints(view).get("return")
            if not isinstance(kind, type):
                raise TableError(f"{spec.key}: проекция без названного типа ответа")
            if kind in self._views:
                raise TableError(f"{spec.key}: проекция {kind.__name__} уже отдана другим автоматом")
            self._views[kind] = (spec.key, view)

    def executor(self, kind: type, run: Callable[[object, str], Outcome | None]) -> None:
        if kind in self._runs:
            raise TableError(f"исполнитель действий {kind.__name__} уже назван")
        self._runs[kind] = run

    def done(self, key: str, outcome: Outcome, *, cur: sqlite3.Cursor | None = None) -> bool:
        if cur is not None:
            return self._done(cur, key, outcome)
        with self._kernel.tx(immediate=True, owner=OWNER) as own:
            return self._done(own, key, outcome)

    def _done(self, cur: sqlite3.Cursor, key: str, outcome: Outcome) -> bool:
        machine = store.effect_close(cur, key, outcome)
        if machine is None:
            return False
        self._step(cur, cast(MachineKey, machine), outcome, 0)
        self._hold.pop(key, None)
        return True

    def journal(self, write: JournalWrite) -> None:
        if self._journal is not None:
            raise TableError("писатель роли журнала уже назван")
        self._journal = write

    # ── чтения ───────────────────────────────────────────────────────────────
    def _spec(self, machine: MachineKey) -> MachineSpec[object]:
        try:
            return self._specs[machine]
        except KeyError:
            raise TableError(f"{machine}: автомат не зарегистрирован") from None

    def _load(self, cur: sqlite3.Cursor, machine: MachineKey) -> Row:
        got = self._stores[machine].load(cur, machine)
        return got if got is not None else self._spec(machine).initial()

    def _reader(self, cur: sqlite3.Cursor | None) -> sqlite3.Cursor:
        return cur if cur is not None else self._kernel.conn().cursor()

    def view(self, kind: type[V], *, cur: sqlite3.Cursor | None = None) -> V:
        try:
            machine, fn = self._views[kind]
        except KeyError:
            raise TableError(f"проекцию {kind.__name__} не отдаёт ни один автомат") from None
        return cast(V, fn(self._load(self._reader(cur), machine)))

    def row(self, machine: MachineKey, *, cur: sqlite3.Cursor | None = None) -> Row:
        self._spec(machine)
        return self._load(self._reader(cur), machine)

    def rows(self) -> tuple[Row, ...]:
        cur = self._reader(None)
        return tuple(self._load(cur, key) for key in self._specs)

    def trace(self, last: int) -> tuple[tuple[str, MachineKey, str, str, str, int], ...]:
        return store.trace_last(self._reader(None), last)

    def due(self, seconds: float) -> Due:
        """Срок через `seconds` секунд: момент, отметка монотонных часов и нынешняя загрузка хоста — сборщикам
        фактов автоматов (в охранах и действиях таблиц часов нет)."""
        return Due(at=self._clock.after(int(seconds)), mono=self._monotonic() + float(seconds), boot=self._booted())

    def _booted(self) -> str:
        with self._lock:
            if self._boot is None:
                self._boot = str(self._boot_read())
            return self._boot

    # ── переход ──────────────────────────────────────────────────────────────
    def send(self, machine: MachineKey, event: Event, *, cur: sqlite3.Cursor | None = None) -> str:
        self._spec(machine)
        with self._kernel.tx(immediate=True, owner=OWNER) as own:
            return self._step(own if cur is None else cur, machine, event, 0)

    def clear_pair(self, cur: sqlite3.Cursor) -> None:
        for key in self._specs:
            self._step(cur, key, Event(UNPAIR), 0)

    def _pick(self, spec: MachineSpec[object], row: Row, event: Event,
              cur: sqlite3.Cursor) -> tuple[Transition[object], object] | None:
        rules = [t for t in spec.table if t.event == event.kind and _matches(t.src, row)]
        if not rules:
            return None                                   # снимок фактов не собирается зря
        facts = spec.facts(cur)
        for t in rules:
            if t.guard(row, event, facts):
                return t, facts
        return None

    def _step(self, cur: sqlite3.Cursor, machine: MachineKey, event: Event, depth: int) -> str:
        if depth > CASCADE_MAX:
            raise TableError(f"{machine}: цепочка событий соседям длиннее {CASCADE_MAX}")
        spec = self._spec(machine)
        row = self._load(cur, machine)
        found = self._pick(spec, row, event, cur)
        if found is None:
            return ""
        rule, facts = found
        nxt: Next = rule.do(row, event, facts)
        new = nxt.row
        if new.machine != machine or new.state not in spec.states or not isinstance(new.data, spec.data):
            raise TableError(f"{machine}: строка {rule.id} отдала строку не по форме автомата")
        moved = (new.state, new.step) != (row.state, row.step)
        now = self._clock.moment()
        new = replace(new, rev=row.rev + 1, entered=now if moved else row.entered)
        self._stores[machine].save(cur, new)
        if moved:
            store.effects_gone(cur, machine)
        queued = False
        for n, effect in enumerate(nxt.effects):
            queued |= store.effect_put(cur, f"{machine}:{new.episode}:{new.rev}:{n}", machine, effect)
        for e in nxt.emits:
            self._events.emit(e.kind, e.variant, e.fields)
        if nxt.role:
            if self._journal is None:
                raise TableError(f"{machine}: строка {rule.id} меняет роль журнала, а писатель роли не назван")
            self._journal(cur, nxt.role, nxt.role_why)
        store.trace_put(cur, now, machine, store.spot(row.state, row.step), event.kind,
                        store.spot(new.state, new.step), new.rev, rule.id)
        for s in nxt.sends:
            self._step(cur, s.machine, s.event, depth + 1)
        if queued and self._kick is not None:
            self._kernel.after_commit(self._kick)
        if new.due is not None and new.due != row.due and self._wake_in is not None:
            self._kernel.after_commit(self._arm)
        return rule.id

    def _arm(self) -> None:
        """Побудка такта к ближайшему сроку. В счёт идут только сроки нынешней загрузки, ещё не наступившие:
        наступивший срок, на который у таблицы нет перехода, ждёт очередного такта и такт по кругу не будит;
        срок чужой загрузки судит такт."""
        if self._wake_in is None:
            return
        try:
            boot = self._booted()
            now = self._monotonic()
            ahead = [r.due.mono for r in self.rows() if r.due is not None and r.due.boot == boot and r.due.mono > now]
        except Exception as e:                            # noqa: BLE001 — не узнать: срок заметит очередной такт
            log.info("автоматы резерва: ближайший срок не прочитан — побудки нет: %s", e)
            return
        if ahead:
            self._wake_in(min(ahead) - now)

    # ── старт и такт ─────────────────────────────────────────────────────────
    def start(self) -> None:
        with self._kernel.tx(immediate=True, owner=OWNER) as cur:
            store.effects_rewait(cur)
            for key, spec in self._specs.items():
                if self._stores[key].load(cur, key) is None:
                    self._stores[key].save(cur, spec.initial())
        for key in self._specs:
            self.send(key, Event(AGENT_STARTED))
        boot = self._booted()
        for row in self.rows():
            if row.due is not None and row.due.boot != boot:
                self._rebooted(row.machine, boot)
        for key, spec in self._specs.items():
            for name in spec.events:
                if name.startswith("start:"):
                    self.send(key, Event(name))

    def _rebooted(self, machine: MachineKey, boot: str) -> None:
        """Срок чужой загрузки: одно событие автомату; срок, оставшийся чужим, — на нынешнюю загрузку по моменту."""
        with self._kernel.tx(immediate=True, owner=OWNER) as cur:
            row = self._load(cur, machine)
            if row.due is None or row.due.boot == boot:
                return
            self._step(cur, machine, Event(HOST_REBOOTED, row.due.at), 0)
            row = self._load(cur, machine)
            if row.due is None or row.due.boot == boot:
                return
            try:
                left = (self._clock.parse(str(row.due.at)) - self._clock.now()).total_seconds()
            except ValueError:
                left = 0.0
            due = Due(at=row.due.at, mono=self._monotonic() + max(0.0, left), boot=boot)
            self._stores[machine].save(cur, replace(row, due=due))

    def tick(self) -> None:
        try:
            boot: str | None = self._booted()
        except Exception as e:                            # noqa: BLE001 — загрузку не узнать: сроки не судим
            log.warning("автоматы резерва: загрузка хоста не прочитана — сроки в этот такт не судятся: %s", e)
            boot = None
        if boot is not None:
            now = self._monotonic()
            for row in self.rows():
                if row.due is None:
                    continue
                if row.due.boot != boot:
                    self._rebooted(row.machine, boot)
                elif now >= row.due.mono:
                    self.send(row.machine, Event(DUE, row.due.at))
        self._drain()
        with self._kernel.tx(immediate=True, owner=OWNER) as cur:
            store.effects_sweep(cur, CLOSED_KEEP)
        self._arm()

    # ── действия ─────────────────────────────────────────────────────────────
    def _run_of(self, effect: object) -> Run | None:
        got = self._runs.get(type(effect))
        if got is None:
            op = getattr(effect, "op", None)
            if op is not None and not isinstance(op, str):
                got = self._runs.get(type(op))
        return got

    def _ready(self) -> list[store.Effect]:
        now = self._monotonic()
        return [e for e in store.effects_waiting(self._reader(None)) if self._hold.get(e[1], 0.0) <= now]

    def _drain(self) -> None:
        if self._pool is not None:
            for item in self._ready():
                self._pool.submit(self._execute, item)
            return
        for _ in range(DRAIN_ROUNDS):
            ready = self._ready()
            if not ready:
                return
            progress = False
            for item in ready:
                progress |= self._execute(item)
            if not progress:
                return

    def _execute(self, item: store.Effect) -> bool:
        """Исполнить одно действие; ответ — исход записан (очередь автомата двинулась)."""
        _n, key, machine, effect, tries = item
        run = self._run_of(effect)
        if run is None:
            log.warning("автоматы резерва: у действия %s (%s) нет исполнителя", key, type(effect).__name__)
            self._hold[key] = self._monotonic() + RETRY_MAX_S
            return False
        with self._kernel.tx(immediate=True, owner=OWNER) as cur:
            if not store.effect_run(cur, key):
                return False
        outcome: Outcome | None
        try:
            outcome = run(effect, key)
        except Exception as e:                            # noqa: BLE001 — сбой исполнителя — «исхода нет», повтор
            log.warning("автоматы резерва: действие %s сорвалось: %s", key, e)
            outcome = None
        if outcome is None:
            with self._kernel.tx(immediate=True, owner=OWNER) as cur:
                store.effect_back(cur, key)
            self._hold[key] = self._monotonic() + min(RETRY_MAX_S, RETRY_BASE_S * (2 ** min(tries, 8)))
            return False
        with self._kernel.tx(immediate=True, owner=OWNER) as cur:
            if store.effect_done(cur, key, outcome):
                self._step(cur, machine, outcome, 0)
        self._hold.pop(key, None)
        if self._pool is not None and self._kick is not None:
            self._kick()                                  # следующее действие автомата — ближайшим тактом
        return True


_ROWS: Final = store.Rows()

__all__ = ["AGENT_STARTED", "CASCADE_MAX", "DUE", "ENGINE_EVENTS", "HOST_REBOOTED", "Machines", "OWNER",
           "RETRY_BASE_S", "RETRY_MAX_S", "TableError", "UNPAIR"]

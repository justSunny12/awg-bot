"""jobs.py — реестр заданий службы хоста (общий слой: его держат модули, которым положены задания).

Задание — работа одного вида (`JobKind`) в своём потоке вне долей исполнителя: второе
того же вида, пока идёт первое, — `busy{why: job, kind}` (скрипт зоны и apt не терпят
параллельных прогонов); задания разных видов идут рядом. Итог — исход `Ran[JobHow]` и
данные исхода для чтения владельца вида (`*_result`); хранится `KEEP_S`, затем номер
забывается. Номера — случайные: клиент не угадает чужой итог.

Работа сама называет свой исход. Отказ шага службы хоста, который работа не разобрала
(`ApiError` программы), становится исходом по тому же правилу, что у скрипта: снята по
сроку — `timeout`; программы нет — `tool_missing`; не запустилась — `spawn`; иное —
`unknown` с текстом отказа. Сбой кода — `unknown` и трасса в журнале: поток не падает.

Сборка без заданий (служба хоста гостевой зоны) держит реестр `Jobs.none()`: начать
задание нельзя — `unavailable{why: jobs}`.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Final, Generic, TypeVar

from awgbot.core.job.model import JOB_ID, KEEP_S, WAIT_MAX, Job, JobHow, JobId, JobKind
from awgbot.core.model import Ran, Why
from awgbot.core.os.host import tail
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

D = TypeVar("D")
MAX_KEPT: Final = 64                     # итогов в памяти; старше — забываются раньше срока


@dataclass(frozen=True)
class Outcome(Generic[D]):
    """Итог работы задания: исход и данные исхода, которых нет в `Ran` (их отдаёт чтение
    владельца вида — `iface.define_result`, `host.port_put_result` и подобные)."""
    ran: Ran[JobHow]
    data: D | None = None


@dataclass
class _Entry:
    id: str
    kind: JobKind
    started: float
    done: bool = False
    outcome: Outcome[Any] | None = None
    finished: float = 0.0

    def view(self) -> Job:
        return Job(JobId(self.id), self.kind, self.outcome.ran if self.done and self.outcome is not None else None)


class Jobs:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic, enabled: bool = True) -> None:
        self.clock: Final = clock
        self._enabled: Final = enabled
        self._lock: Final = threading.Lock()
        self._cond: Final = threading.Condition(self._lock)
        self._jobs: dict[str, _Entry] = {}

    @classmethod
    def none(cls) -> "Jobs":
        """Реестр сборки без заданий: `start` — `unavailable{why: jobs}`."""
        return cls(enabled=False)

    # ── для модулей службы хоста ─────────────────────────────────────────────
    def start(self, kind: JobKind, run: Callable[[], Outcome[Any]]) -> JobId:
        """Начать работу `run` заданием вида `kind`; идёт такое же — `busy{why: job, kind}`."""
        if not self._enabled:
            raise ApiError("unavailable", {"why": "jobs"})
        with self._lock:
            self._sweep()
            if any(e.kind == kind and not e.done for e in self._jobs.values()):
                raise ApiError("busy", {"why": "job", "kind": kind})
            entry = _Entry(secrets.token_hex(JOB_ID // 2), kind, self.clock())
            self._jobs[entry.id] = entry
        try:
            threading.Thread(target=self._work, args=(entry, run), name=f"core-job-{kind}", daemon=True).start()
        except BaseException:
            # поток не встал (потолок потоков процесса): задания нет, и вид не держится «занятым»
            # до перезапуска службы хоста
            with self._lock:
                self._jobs.pop(entry.id, None)
            raise
        log.info("задание %s (%s) начато", entry.id, kind)
        return JobId(entry.id)

    def result(self, id: str, kind: JobKind) -> Outcome[Any]:
        """Законченное задание вида `kind`: исход и данные. Нет такого, оно чужого вида или
        ещё идёт — `invalid{path: job, why: unknown}`: номера чужих заданий так не перебрать."""
        with self._lock:
            self._sweep()
            entry = self._jobs.get(id)
            if entry is None or entry.kind != kind or not entry.done or entry.outcome is None:
                raise invalid("job", "unknown")
            return entry.outcome

    def _work(self, entry: _Entry, run: Callable[[], Outcome[Any]]) -> None:
        try:
            got = run()
        except ApiError as e:
            got = Outcome(_fault(e))
        except Exception as e:                       # noqa: BLE001 — итог кодом, поток не падает
            log.exception("задание %s (%s): сбой", entry.id, entry.kind)
            got = Outcome(Ran("refused", why="unknown", text=tail(type(e).__name__)))
        with self._cond:
            entry.done, entry.outcome, entry.finished = True, got, self.clock()
            self._cond.notify_all()
        ran = got.ran
        log.info("задание %s (%s): %s %s", entry.id, entry.kind, ran.end, ran.how or ran.why or "")

    # ── чтения (их отдаёт модуль job) ────────────────────────────────────────
    def wait(self, id: str, seconds: int) -> Job:
        deadline = self.clock() + min(float(seconds), float(WAIT_MAX))
        with self._cond:
            self._sweep()                                # итог старше срока — забыт и здесь, а не только при новом задании
            entry = self._jobs.get(id)
            if entry is None:
                raise invalid("id", "unknown")
            while not entry.done:
                left = deadline - self.clock()
                if left <= 0:
                    break
                self._cond.wait(left)
            return entry.view()

    def running(self) -> tuple[Job, ...]:
        with self._lock:
            return tuple(e.view() for e in self._jobs.values() if not e.done)

    def _sweep(self) -> None:
        now = self.clock()
        for key in [k for k, e in self._jobs.items() if e.done and now - e.finished > KEEP_S]:
            del self._jobs[key]
        done = sorted((e for e in self._jobs.values() if e.done), key=lambda e: e.finished)
        for e in done[:max(0, len(done) - MAX_KEPT)]:
            del self._jobs[e.id]


def _fault(e: ApiError) -> Ran[JobHow]:
    """Отказ шага службы хоста, который работа не разобрала сама, — исходом задания."""
    why = e.data.get("why")
    detail = str(e.data.get("detail") or "")
    if e.name == "failed" and why == "timeout":
        return Ran("timeout", text=tail(detail))
    code: Why = ("tool_missing" if e.name == "unavailable" and why == "program"
                 else "spawn" if e.name == "failed" and why == "spawn" else "unknown")
    if code == "unknown":
        log.warning("задание: отказ шага %s %s без кода исхода", e.name, why or "")
    return Ran("refused", why=code, text=tail(" ".join(x for x in (e.name, str(why or ""), detail) if x)))


__all__ = ["MAX_KEPT", "Outcome", "Jobs"]

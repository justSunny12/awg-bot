"""jobs.py — реестр заданий core (общий слой: его держат модули, которым положены задания).

Задание — работа одного вида (`kind`) в своём потоке вне долей исполнителя:
второе того же вида, пока идёт первое, — `busy{why: job}` (скрипт зоны и apt
не терпят параллельных прогонов); задания разных видов идут рядом. Итог — как у скрипта:
удалось ли, строка-итог, хвост вывода; хранится `KEEP_S`, затем номер
забывается. Исключение в работе — итог «не удалось» со словами, а не падение
потока. Номера — случайные: клиент не угадает чужой итог.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable, Collection, Final

from awgbot.core.job.model import JOB_ID, KIND, OUT_MAX, WAIT_MAX, Job, JobId
from awgbot.core.link.model import Script
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

KEEP_S: Final = 3600.0                   # итог хранится час
MAX_KEPT: Final = 64                     # итогов в памяти; старше — забываются раньше срока


@dataclass
class _Entry:
    id: str
    kind: str
    started: float
    done: bool = False
    ok: bool = False
    how: str = ""
    out: str = ""
    finished: float = 0.0

    def view(self) -> Job:
        return Job(JobId(self.id), self.kind[:KIND], self.done, self.ok, self.how[:64], self.out[-OUT_MAX:])


class Jobs:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock: Final = clock
        self._lock: Final = threading.Lock()
        self._cond: Final = threading.Condition(self._lock)
        self._jobs: dict[str, _Entry] = {}

    # ── для модулей core ─────────────────────────────────────────────────────
    def start(self, kind: str, run: Callable[[], Script]) -> JobId:
        """Начать работу `run` заданием вида `kind`; идёт такое же — `busy`."""
        with self._lock:
            self._sweep()
            if any(e.kind == kind and not e.done for e in self._jobs.values()):
                raise ApiError("busy", {"why": "job", "kind": kind[:KIND]})
            entry = _Entry(secrets.token_hex(JOB_ID // 2), kind, self._clock())
            self._jobs[entry.id] = entry
        threading.Thread(target=self._work, args=(entry, run), name=f"core-job-{kind}", daemon=True).start()
        log.info("задание %s (%s) начато", entry.id, kind)
        return JobId(entry.id)

    def _work(self, entry: _Entry, run: Callable[[], Script]) -> None:
        try:
            got = run()
            ok, how, out = bool(got.ok), str(got.how), str(got.out)
        except ApiError as e:
            ok, how, out = False, e.name, str(e.data.get("tail") or e.data.get("why") or "")
        except Exception as e:                       # noqa: BLE001 — итог словами, поток не падает
            log.exception("задание %s (%s): сбой", entry.id, entry.kind)
            ok, how, out = False, "error", str(e)[:200]
        with self._cond:
            entry.done, entry.ok, entry.how, entry.out, entry.finished = True, ok, how, out, self._clock()
            self._cond.notify_all()
        log.info("задание %s (%s) %s: %s", entry.id, entry.kind, "удалось" if ok else "не удалось", how or out[-120:])

    # ── чтения (их отдаёт модуль job) ────────────────────────────────────────
    def wait(self, id: str, seconds: int) -> Job:
        deadline = self._clock() + min(float(seconds), float(WAIT_MAX))
        with self._cond:
            self._sweep()                                # итог старше часа — забыт и здесь, а не только при новом задании
            entry = self._jobs.get(id)
            if entry is None:
                raise invalid("id", "unknown")
            while not entry.done:
                left = deadline - self._clock()
                if left <= 0:
                    break
                self._cond.wait(left)
            return entry.view()

    def output(self, id: str, kinds: Collection[str]) -> tuple[bool, str]:
        """Законченное задание одного из видов `kinds`: удалось ли и вывод целиком
        (итог `wait` несёт только хвост). Нет такого, оно чужого вида или ещё
        идёт — `invalid{id: unknown}`: номера чужих заданий так не перебрать."""
        with self._lock:
            self._sweep()
            entry = self._jobs.get(id)
            if entry is None or entry.kind not in kinds or not entry.done:
                raise invalid("id", "unknown")
            return entry.ok, entry.out

    def running(self) -> tuple[Job, ...]:
        with self._lock:
            return tuple(e.view() for e in self._jobs.values() if not e.done)

    def _sweep(self) -> None:
        now = self._clock()
        for key in [k for k, e in self._jobs.items() if e.done and now - e.finished > KEEP_S]:
            del self._jobs[key]
        done = sorted((e for e in self._jobs.values() if e.done), key=lambda e: e.finished)
        for e in done[:max(0, len(done) - MAX_KEPT)]:
            del self._jobs[e.id]

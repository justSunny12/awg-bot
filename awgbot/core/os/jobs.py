"""jobs.py — реестр заданий службы хоста (общий слой: его держат модули, которым положены задания).

Задание — работа одного вида (`JobKind`) в своём потоке вне долей исполнителя: второе
того же вида, пока идёт первое, — `busy{why: job, kind}` (скрипты поставки и apt не терпят
параллельных прогонов); задания разных видов идут рядом. Итог — исход `Ran[JobHow]` и
данные исхода для чтения владельца вида (`*_result`); хранится `KEEP_S`, затем номер
забывается. Номера — случайные: клиент не угадает чужой итог.

Работа сама называет свой исход. Отказ шага службы хоста, который работа не разобрала
(`ApiError` программы), становится исходом по тому же правилу, что у скрипта: снята по
сроку — `timeout`; программы нет — `tool_missing`; не запустилась — `spawn`; иное —
`unknown` с текстом отказа. Сбой кода — `unknown` и трасса в журнале: поток не падает.

Вход заданий (`guard`) — проверка владельца установки под замком реестра: идёт установка или
архив как раз принимается — заданию отказ, и её ответ с новым заданием неделимы (установка
судит о заданиях под своим замком тем же реестром). Пока идёт хоть одно задание, реестр
держит `flock` на файле замка заданий: установщик из терминала узнаёт о заданиях пробой
этого замка, без сокета и без отметки с номером процесса, — умер процесс, ядро замок
отпустило, устаревшего состояния не бывает. Замок берётся на переходе «заданий 0 → 1» и
отпускается на «1 → 0»; не взят за `LOCK_WAIT_S` (его как раз пробует установщик) —
заданию `busy{why: update}`.

Порядок пары: каждая сторона сначала ставит своё, потом читает чужое. Служба хоста на
переходе «0 → 1» сначала берёт замок заданий и только под ним зовёт вход (он читает
отметку установщика); установщик сначала пишет отметку, потом пробует замок. Пройти оба не
могут: либо проба видит замок, либо вход видит отметку. При одновременном входе отказ могут
получить оба — повтор пройдёт. Вход отказал, а других заданий нет, — замок отпускается.

Остановка службы хоста ждёт идущие задания до конца (`drain`): оборванный посреди шаг
(пакет, скрипт поставки) оставил бы хост наполовину переделанным. С её начала новые задания
не принимаются (`busy{why: update}`): принятое после неё оборвал бы выход процесса. Ожидание
итога (`wait`) с её начала отвечает сразу нынешним видом задания, как по истечении срока
(`close`): остановленный агент ответа уже не ждёт, а остановка не ждёт его чтения.
"""
from __future__ import annotations

import fcntl
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Final, Generic, TypeVar

from awgbot.core.job.model import JOB_ID, KEEP_S, WAIT_MAX, Job, JobHow, JobId, JobKind
from awgbot.core.model import Ran, Why
from awgbot.core.os.host import errno_word, tail
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

D = TypeVar("D")
MAX_KEPT: Final = 64                     # итогов в памяти; старше — забываются раньше срока
LOCK_WAIT_S: Final = 2.0                 # с — замок заданий занят пробой установщика: дольше задание не ждёт
LOCK_POLL_S: Final = 0.05                # шаг повторной попытки взять замок заданий
DRAIN_LOG_S: Final = 30.0                # строка журнала об идущих заданиях, пока остановка их ждёт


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
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock: Final = clock
        self._lock: Final = threading.Lock()
        self._cond: Final = threading.Condition(self._lock)
        self._jobs: dict[str, _Entry] = {}
        self._admit: Callable[[], None] | None = None
        self._lock_path: str | None = None
        self._lock_fd: int | None = None
        self._closed = False                     # остановка началась: приём заданий закрыт

    def guard(self, admit: Callable[[], None], *, lock: str | None) -> None:
        """Вход заданий: `admit` зовётся под замком реестра перед каждым новым заданием и
        отказывает ему своим `ApiError`; `lock` — настоящий путь файла замка заданий (`None` —
        замка нет: каталога состояния нет, установщика тоже). Зовёт сборка один раз."""
        self._admit = admit
        self._lock_path = lock

    # ── для модулей службы хоста ─────────────────────────────────────────────
    def start(self, kind: JobKind, run: Callable[[], Outcome[Any]]) -> JobId:
        """Начать работу `run` заданием вида `kind`; идёт такое же — `busy{why: job, kind}`;
        остановка уже началась — `busy{why: update}`."""
        with self._lock:
            if self._closed:
                raise ApiError("busy", {"why": "update"})
            self._sweep()
            if any(e.kind == kind and not e.done for e in self._jobs.values()):
                raise ApiError("busy", {"why": "job", "kind": kind})
            if not self._busy():
                self._take()                     # замок раньше отметки установщика — см. шапку
            try:
                if self._admit is not None:
                    self._admit()
            except BaseException:
                if not self._busy():
                    self._drop()
                raise
            entry = _Entry(secrets.token_hex(JOB_ID // 2), kind, self.clock())
            self._jobs[entry.id] = entry
        try:
            threading.Thread(target=self._work, args=(entry, run), name=f"core-job-{kind}", daemon=True).start()
        except BaseException:
            # поток не встал (потолок потоков процесса): задания нет, и вид не держится «занятым»
            # до перезапуска службы хоста
            with self._lock:
                self._jobs.pop(entry.id, None)
                if not self._busy():
                    self._drop()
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
        # исход заранее: работа, вышедшая мимо `Exception` (SystemExit и подобные), всё равно
        # кончается — иначе замок заданий держался бы, а остановка ждала бы её до SIGKILL
        got: Outcome[Any] = Outcome(Ran("refused", why="unknown"))
        try:
            got = run()
        except ApiError as e:
            got = Outcome(_fault(e))
        except Exception as e:                       # noqa: BLE001 — итог кодом, поток не падает
            log.exception("задание %s (%s): сбой", entry.id, entry.kind)
            got = Outcome(Ran("refused", why="unknown", text=tail(type(e).__name__)))
        finally:
            with self._cond:
                entry.done, entry.outcome, entry.finished = True, got, self.clock()
                if not self._busy():
                    self._drop()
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
            while not entry.done and not self._closed:
                left = deadline - self.clock()
                if left <= 0:
                    break
                self._cond.wait(left)
            return entry.view()

    def running(self) -> tuple[Job, ...]:
        with self._lock:
            return tuple(e.view() for e in self._jobs.values() if not e.done)

    def close(self) -> None:
        """Начало остановки: приём заданий закрыт, ожидающие итога отвечают сразу; идущие
        задания идут дальше."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def drain(self) -> None:
        """Закрыть приём заданий (`close`) и ждать, пока не кончатся идущие (остановка службы хоста):
        своего срока у ожидания нет — у каждого задания свой предел. Строка журнала — что идёт
        и сколько — сразу, раз в `DRAIN_LOG_S` и при конце каждого задания."""
        self.close()
        with self._cond:
            while self._busy():
                now = self.clock()
                log.info("остановка ждёт задания: %s", ", ".join(
                    f"{e.kind} ({int(now - e.started)} с)" for e in self._jobs.values() if not e.done))
                self._cond.wait(DRAIN_LOG_S)

    # ── замок заданий (под замком реестра) ───────────────────────────────────
    def _busy(self) -> bool:
        return any(not e.done for e in self._jobs.values())

    def _take(self) -> None:
        """Взять замок заданий за `LOCK_WAIT_S`; занят — `busy{why: update}`; файл не открылся —
        `failed{why: lock}`: задание без замка установщик не увидел бы."""
        if self._lock_path is None or self._lock_fd is not None:
            return
        try:
            fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError as e:
            raise ApiError("failed", {"why": "lock", "detail": errno_word(e)}) from None
        try:
            os.fchmod(fd, 0o600)
            deadline = self.clock() + LOCK_WAIT_S
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if self.clock() >= deadline:
                        raise ApiError("busy", {"why": "update"}) from None
                    time.sleep(LOCK_POLL_S)
        except OSError as e:
            os.close(fd)
            raise ApiError("failed", {"why": "lock", "detail": errno_word(e)}) from None
        except BaseException:
            os.close(fd)
            raise
        self._lock_fd = fd

    def _drop(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)                  # закрытие отпускает flock
            self._lock_fd = None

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


__all__ = ["MAX_KEPT", "LOCK_WAIT_S", "DRAIN_LOG_S", "Outcome", "Jobs"]

"""engine.py — исполнитель расписания процесса агента (APScheduler) для планировщика ядра: ядро его не
импортирует, создаёт и передаёт вход процесса (`agent/main.py`)."""
from __future__ import annotations

import contextlib
import logging
import threading
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Final

from awgbot.agent.kernel.schedlog import SkipLog


class Engine:
    """Исполнитель расписания — APScheduler. Такты по часам несут свой пояс сами (`Scheduler._schedule`), `zone` —
    пояс показа на момент старта: в нём строки журнала исполнителя. Пояс известен только после первой
    сверки настроек (шаг старта `settings.load`), а такты регистрируются до шагов старта, поэтому задания
    до старта копятся (то же имя — заменяет прежнее) и ставятся при старте; поставленные после него
    (пересчёт расписания) идут сразу. Замок: пересчёт по правке настройки приходит из другого потока и
    во время старта — без замка задание, дописанное между перекладкой и подменой, терялось бы молча."""

    def __init__(self, zone: Callable[[], tzinfo]) -> None:
        self._zone: Final = zone
        self._lock: Final = threading.Lock()
        self._held: list[tuple[Callable[[], None], str, dict[str, Any]]] = []
        self._real: Any = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._real is not None and bool(self._real.running)

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> None:
        with self._lock:
            if self._real is None:
                self._held = [h for h in self._held if h[2].get("id") != kw.get("id")] + [(func, trigger, kw)]
            else:
                self._real.add_job(func, trigger, **kw)

    def remove_job(self, job_id: str) -> None:
        with self._lock:
            if self._real is None:
                self._held = [h for h in self._held if h[2].get("id") != job_id]
                return
            with contextlib.suppress(LookupError):       # JobLookupError — наследник KeyError
                self._real.remove_job(job_id)

    def clock_moved(self, step: float) -> None:
        """Часы хоста перевели на `step` секунд. Назад — запуск периодического такта, оставшийся по прежним часам
        дальше своего периода, сдвигается на столько же; вперёд — исполнитель справляется сам. Такты по часам не
        трогаются: их час — час хоста."""
        from apscheduler.triggers.interval import IntervalTrigger
        with self._lock:
            real = self._real
        if real is None or step >= 0:
            return
        now = datetime.now(timezone.utc)
        for job in real.get_jobs():
            if not isinstance(job.trigger, IntervalTrigger) or job.next_run_time is None:
                continue
            last = now + job.trigger.interval + timedelta(seconds=job.trigger.jitter or 0)
            if job.next_run_time <= last:                # поставлен уже по новым часам
                continue
            at = min(last, max(now, job.next_run_time + timedelta(seconds=step)))
            with contextlib.suppress(LookupError):       # такт сняли между перечнем и правкой
                real.modify_job(job.id, next_run_time=at)

    def start(self) -> None:
        from apscheduler.events import EVENT_JOB_SUBMITTED
        from apscheduler.schedulers.background import BackgroundScheduler
        skips = SkipLog(logging.getLogger("apscheduler.scheduler"))
        real = BackgroundScheduler(timezone=self._zone(), logger=skips)
        real.add_listener(skips.submitted, EVENT_JOB_SUBMITTED)
        with self._lock:
            for func, trigger, kw in self._held:
                real.add_job(func, trigger, **kw)
            self._held.clear()
            self._real = real
            real.start()

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            real = self._real
        if real is not None:                             # вне замка: ожидание хода не держит пересчёт
            real.shutdown(wait=wait)


__all__ = ["Engine"]

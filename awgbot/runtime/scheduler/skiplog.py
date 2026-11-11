"""skiplog.py — часть пакета scheduler (см. __init__): пропуск запуска задания,
пока прошлый ещё идёт, — строкой не чаще раза в минуту на задание, с числом
пропусков, а не строкой на каждый пропуск.

APScheduler на каждый пропуск (max_instances достигнут) пишет предупреждение
«Execution of job … skipped: maximum number of running instances reached».
Задание с тактом в 3 с, застрявшее на медленном DNS, давало так строку каждые
3 с минутами подряд и заслоняло журнал. Правило общее для всех заданий всех
планировщиков ролей (JobScheduler): журналом планировщика служит SkipLog —
пропуск он считает сам, прочие строки отдаёт журналу APScheduler как есть.

По заданию: первый пропуск — строкой сразу; дальше — строкой раз в EVERY_S с
числом пропусков за это время; когда запуск снова принят исполнителем
(событие EVENT_JOB_SUBMITTED), — строкой с остатком, если он есть, и счёт
начинается заново.
"""
from __future__ import annotations

import logging
import time

log = logging.getLogger("awgbot.scheduler")

# дословно строка APScheduler 3.x (BaseScheduler._process_jobs); сверяет тест
SKIP_FMT = 'Execution of job "%s" skipped: maximum number of running instances reached (%d)'
EVERY_S = 60.0


class SkipLog:
    """Журнал планировщика: пропуски заданий — сводкой, остальное — журналу `base`."""

    def __init__(self, base: logging.Logger, *, every: float = EVERY_S, clock=time.monotonic):
        self._base, self._every, self._clock = base, float(every), clock
        self._seen: dict[str, list] = {}         # id задания → [имя, момент последней строки, пропусков после неё]

    def warning(self, msg, *args, **kwargs) -> None:
        if msg == SKIP_FMT and args:
            self._skip(args[0])
            return
        self._base.warning(msg, *args, **kwargs)

    def _skip(self, job) -> None:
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
            log.warning("задание %s: прошлый запуск ещё идёт — пропусков за %d с: %d", seen[0], int(now - seen[1]), seen[2])
            seen[1], seen[2] = now, 0

    def submitted(self, event) -> None:
        """Слушатель EVENT_JOB_SUBMITTED: запуск принят — пропуски этого задания кончились."""
        seen = self._seen.pop(str(getattr(event, "job_id", "") or ""), None)
        if seen and seen[2]:
            log.warning("задание %s: прошлый запуск закончился — пропусков за %d с: %d",
                        seen[0], int(self._clock() - seen[1]), seen[2])

    def __getattr__(self, name):
        return getattr(self._base, name)

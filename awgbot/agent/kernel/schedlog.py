"""schedlog.py — строки журнала планировщика: сбой хода такта и правило его повтора, сбой долгой задачи, пропуск
запуска исполнителем расписания.

Правила — шапка `sched.py`. Журнал один — `awgbot.kernel.sched`: строки планировщика ищут по нему, в каком бы
модуле исполнения они ни родились.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Final

from .errors import WriteBusy
from .host.errors import HostRefused, gone, unsettled
from .sched import FAIL_RETRY_MAX_S, FAIL_RETRY_S, OnDemand, OnStart

log = logging.getLogger("awgbot.kernel.sched")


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



# ── сбой такта и долгой задачи ───────────────────────────────────────────────

def _calm(e: BaseException) -> str:
    """Причина сбоя, которая не поломка кода, — словами для строки без трассы; иначе пусто."""
    if isinstance(e, WriteBusy):
        return str(e)
    if isinstance(e, HostRefused) and unsettled(e.refusal):
        return f"служба хоста не дала итога ({e})"
    return ""


def host_gone(e: BaseException) -> bool:
    """Ход упал оттого, что служба хоста пропала (отказ транспорта), а не отказала живой: её возврат — повод
    повторить ход, не дожидаясь шага (`Scheduler.host_back`)."""
    return isinstance(e, HostRefused) and gone(e.refusal)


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
            log.warning("такт %s: %s — следующий запуск по расписанию", name, calm)
        else:
            log.exception("такт %s: сбой — следующий запуск по расписанию", name)
        return None
    pause = min(FAIL_RETRY_MAX_S, FAIL_RETRY_S * 2 ** min(fails - 1, 16))
    if calm:
        log.warning("такт %s: %s — повтор через %d с", name, calm, pause)
    else:
        log.exception("такт %s: сбой — повтор через %d с", name, pause)
    return float(pause)


def task_failed(name: str, e: BaseException, pause: float, away: bool) -> bool:
    """Строка журнала об упавшей долгой задаче; ответ — сказана ли пропажа службы хоста. Служба хоста пропала
    (отказ транспорта: перезапуск, падение) — это не сбой задачи: строка одна на пропажу, без трассы; `away` —
    пропажа уже сказана (задача, прожившая дольше своей паузы, его сбрасывает: это уже новая пропажа). Иной
    отказ — и отказ живой службы хоста тоже — строка с трассой; кроме замка записи (`WriteBusy`): строка без трассы."""
    if isinstance(e, WriteBusy):
        log.warning("задача %s: %s — перезапуск через %.0f с", name, e, pause)
        return False
    if not (isinstance(e, HostRefused) and gone(e.refusal)):
        log.error("задача %s упала — перезапуск через %.0f с", name, pause, exc_info=e)
        return False
    if not away:
        log.warning("задача %s: служба хоста не отвечает — жду", name)
    return True


__all__ = ["SKIP_EVERY_S", "SKIP_FMT", "SkipLog", "host_gone", "job_failed", "task_failed"]

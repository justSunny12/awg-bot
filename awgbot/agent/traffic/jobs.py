"""jobs.py — такты модуля traffic.

- `traffic.poll` — период из `app.scheduler.traffic_poll_minutes`, сразу на старте, местный, без
  сдвига: опрос, затем пределы. Счётчики пишутся и под следованием за вторым сервером; запись причин
  пределов ядро тогда отвергнет — такт «пропущен»;
- `traffic.month` — месячный сброс в назначенный день и час (`late="run"`), такт-решение;
- `traffic.month_catchup` — раз в час со сдвигом, сразу на старте, такт-решение: тот же сброс, если
  назначенный момент месяца прошёл (сброс, пропущенный простоем или отложенный следованием, встаёт
  вскоре после возврата).
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.sched import Every, Job, Monthly, When
from awgbot.agent.traffic.model import POLL_MINUTES, RESET_DAY, RESET_HOUR
from awgbot.proto.types import Moment

POLL_JOB: Final = "traffic.poll"
MONTH_JOB: Final = "traffic.month"
CATCHUP_JOB: Final = "traffic.month_catchup"
CATCHUP_EVERY_S: Final = 3600
CATCHUP_JITTER_S: Final = 600


def _run(fn: Callable[[], None]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


def jobs(conf: Conf, *, poll: Callable[[], None], month: Callable[[], None],
         catchup: Callable[[], None]) -> tuple[Job, ...]:
    def poll_when() -> When:
        return Every(60 * int(conf.get(POLL_MINUTES)))

    def month_when() -> When:
        return Monthly(int(conf.get(RESET_DAY)), int(conf.get(RESET_HOUR)))

    return (Job(POLL_JOB, poll_when, _run(poll), rethink=(POLL_MINUTES,), at_start=True),
            Job(MONTH_JOB, month_when, _run(month), late="run", rethink=(RESET_DAY, RESET_HOUR), acts="decision"),
            Job(CATCHUP_JOB, Every(CATCHUP_EVERY_S), _run(catchup), jitter=CATCHUP_JITTER_S, late="run",
                at_start=True, acts="decision"))


__all__ = ["CATCHUP_JOB", "MONTH_JOB", "POLL_JOB", "jobs"]

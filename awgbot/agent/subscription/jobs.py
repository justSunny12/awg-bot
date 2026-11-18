"""jobs.py — такты модуля subscription.

- `subscription.expiry` — период из `app.scheduler.expiry_check_minutes`, сразу на старте, местный, без
  сдвига, такт-решение: сроки, затем приостановки с вышедшим сроком;
- `subscription.mail_codes` — период из `email.poll_interval_sec`, ходит в сеть (сдвиг — 30 % периода),
  будится записью `notify.mail` (ящик настроили), такт-решение: под следованием ящик читает тот, кто
  пишет решения — двоим один код не разделить. Ящик читается, только пока есть приостановка с кодом.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.sched import Every, Job, When
from awgbot.agent.subscription.model import EXPIRY_MINUTES, MAIL_POLL_S
from awgbot.proto.types import Moment

EXPIRY_JOB: Final = "subscription.expiry"
MAIL_JOB: Final = "subscription.mail_codes"
JITTER_SHARE: Final = 0.3
MAIL_FLOOR_S: Final = 60


def _run(fn: Callable[[], None]) -> Callable[[], Moment | None]:
    def run() -> Moment | None:
        fn()
        return None
    return run


def mail_period(conf: Conf) -> int:
    return max(MAIL_FLOOR_S, int(conf.get(MAIL_POLL_S)))


def jobs(conf: Conf, *, expiry: Callable[[], None], mail: Callable[[], None]) -> tuple[Job, ...]:
    def expiry_when() -> When:
        return Every(60 * int(conf.get(EXPIRY_MINUTES)))

    def mail_when() -> When:
        return Every(mail_period(conf))

    # сдвиг считается от периода на момент сборки: регистрация сверяет его с периодом, а период не
    # короче `MAIL_FLOOR_S`
    jitter = int(mail_period(conf) * JITTER_SHARE)
    return (Job(EXPIRY_JOB, expiry_when, _run(expiry), rethink=(EXPIRY_MINUTES,), at_start=True, acts="decision"),
            Job(MAIL_JOB, mail_when, _run(mail), network=True, jitter=jitter, rethink=(MAIL_POLL_S,),
                wake=("notify.mail",), acts="decision"))


__all__ = ["EXPIRY_JOB", "MAIL_JOB", "jobs", "mail_period"]

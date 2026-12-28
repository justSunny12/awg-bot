"""schedtimer.py — `Timer` модулям над планировщиком процесса (`schedrun.Scheduler`): просьбы о своих тактах и период
такта `monitor`. Отдельно от планировщика — по размеру файла; внутренности планировщика зовёт как его часть ядра."""
from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from awgbot.agent.kernel.schedrun import Scheduler


class SchedTimer:
    """`Timer` модулям: просьбы о своих тактах."""

    def __init__(self, sched: Scheduler) -> None:
        self._sched: Final = sched

    def wake(self, name: str) -> None:
        self._sched._check_name(name)
        self._sched._defer(name, 0.0)

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        self._sched._check_name(name)
        self._sched._defer(name, float(max(0, seconds)), max(0, jitter), put=self._sched._dues.later)

    def cancel(self, name: str) -> None:
        self._sched._check_name(name)
        with self._sched._cond:
            self._sched._dues.cancel(name)

    def monitor_s(self) -> int:
        return self._sched.monitor_s()


__all__ = ["SchedTimer"]

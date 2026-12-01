"""_quiet.py — тихие часы уведомлений: доставить ли строку и сводку без звука.

Будет ли уведомление беспокоить ночью — решение того же рода, что «будет ли оно вообще» и «свернуть
ли в сводку», поэтому его принимает очередь при выдаче, а интерфейс исполняет готовый признак
`quiet`: настройку он не читает, и правило у строки и сводки одно. Срочное звучит и в тихие часы —
ради него уведомление и шлётся.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.notify.eventq import _text
from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START, Urgency


def window(on: bool, start: int, end: int, hour: int) -> bool:
    """Час пояса показа — в окне тихих часов. Выключены — нет; start == end — окно пустое;
    start < end — start ≤ час < end; иначе окно через полночь — час ≥ start или час < end."""
    if not on or start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def quiet(urgency: Urgency, calm: bool) -> bool:
    """silent — всегда; normal — `calm` (окно сейчас); critical — никогда."""
    if urgency == "silent":
        return True
    if urgency == "critical":
        return False
    return calm


class Hours:
    def __init__(self, conf: Conf, clock: Clock) -> None:
        self._conf: Final = conf
        self._clock: Final = clock

    def now(self) -> bool:
        """Окно сейчас: `QUIET_*` из `conf.get` (правка видна на следующей выдаче), час — `clock.now()`
        в поясе `_text.zone(conf.tz())`."""
        on = bool(self._conf.get(QUIET_ON))
        if not on:
            return False
        hour = self._clock.now().astimezone(_text.zone(self._conf.tz())).hour
        return window(on, int(self._conf.get(QUIET_START)), int(self._conf.get(QUIET_END)), hour)


__all__ = ["Hours", "quiet", "window"]

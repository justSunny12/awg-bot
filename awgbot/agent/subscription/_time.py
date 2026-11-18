"""_time.py — время модуля subscription.

Месяц и год сдвигает функция сборки (`Clock.shift`), дни — здесь, но в поясе показа, как и она: момент
из базы (пояс хранения) переводится в пояс показа установки (`Conf.tz()`), иначе через переход на
летнее время срок уезжал бы на час. Разности моментов — по абсолютному времени (`seconds`).
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Final

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.common import clock as zones

DAY_S: Final = 86400
_OFFSET: Final = re.compile(r"UTC([+-])(\d{1,2})(?::(\d{2}))?")


def zone(name: str) -> tzinfo:
    """Пояс показа по имени (IANA или «UTC+5»); не разобрать — пояс хранения."""
    tz = zones.load(name)
    if tz is not None:
        return tz
    found = _OFFSET.fullmatch(name.strip())
    if found is not None:
        sign = 1 if found.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(found.group(2)), minutes=int(found.group(3) or 0)))
    return timezone.utc if name.strip() == "UTC" else STORE_TZ


class Time:
    """Часы ядра в поясе показа."""

    def __init__(self, clock: Clock, conf: Conf) -> None:
        self._clock: Final = clock
        self._conf: Final = conf

    def now(self) -> datetime:
        return self._clock.now().astimezone(zone(self._conf.tz()))

    def local(self, moment: str) -> datetime:
        """Момент хранения — в поясе показа."""
        return self._clock.parse(moment).astimezone(zone(self._conf.tz()))

    def moment(self, at: datetime | None = None) -> str:
        return str(self._clock.moment(at))

    def shift(self, at: datetime, kind: str, extra_seconds: int = 0) -> datetime:
        return self._clock.shift(at, kind, extra_seconds)

    def days(self, moment: str, days: int) -> str:
        """Момент плюс (минус) календарные дни в поясе показа."""
        return self.moment(self.local(moment) + timedelta(days=int(days)))


def seconds(since: datetime, until: datetime) -> float:
    """Секунды от `since` до `until` по абсолютному времени."""
    return until.timestamp() - since.timestamp()


def ceil_days(secs: float) -> int:
    return int(math.ceil(secs / float(DAY_S)))


__all__ = ["DAY_S", "Time", "ceil_days", "seconds", "zone"]

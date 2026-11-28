"""_time.py — время модуля subscription.

Сдвиг на период и на дни — здесь, в поясе показа: момент из базы (пояс хранения) переводится в пояс
показа установки (`Conf.tz()`), иначе через переход на летнее время срок уезжал бы на час, а месяц
кончался бы не тем числом. Разности моментов — по абсолютному времени (`seconds`).
"""
from __future__ import annotations

import calendar
import math
from datetime import datetime, timedelta
from typing import Final

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.common.clock import show_zone

DAY_S: Final = 86400
_DAYS: Final = {"day": 1, "week": 7}                 # по стенным часам пояса показа
_MONTHS: Final = {"month": 1, "year": 12}            # календарно; дня нет в месяце конца — последний день месяца


class Time:
    """Часы ядра в поясе показа."""

    def __init__(self, clock: Clock, conf: Conf) -> None:
        self._clock: Final = clock
        self._conf: Final = conf

    def now(self) -> datetime:
        return self._clock.now().astimezone(show_zone(self._conf.tz(), STORE_TZ))

    def local(self, moment: str) -> datetime:
        """Момент хранения — в поясе показа."""
        return self._clock.parse(moment).astimezone(show_zone(self._conf.tz(), STORE_TZ))

    def moment(self, at: datetime | None = None) -> str:
        return str(self._clock.moment(at))

    def shift(self, at: datetime, kind: str, extra_seconds: int = 0) -> datetime:
        """Конец периода вида `kind`, начатого в `at`, плюс `extra_seconds`. День и неделя — по стенным часам
        пояса показа (срок кончается в тот же час на циферблате и через переход на летнее время), месяц и
        год — календарно там же (31 января + месяц — последний день февраля). Остаток `extra_seconds` —
        настоящие секунды (неистраченное при продлении считается по абсолютному времени) и прибавляется по
        абсолютному времени. Вид не из перечня — `ValueError`."""
        local = at.astimezone(show_zone(self._conf.tz(), STORE_TZ))
        if kind in _DAYS:
            end = local + timedelta(days=_DAYS[kind])
        elif kind in _MONTHS:
            end = _add_months(local, _MONTHS[kind])
        else:
            raise ValueError(f"период {kind!r} не из перечня")
        return datetime.fromtimestamp(end.timestamp() + int(extra_seconds), at.tzinfo)

    def days(self, moment: str, days: int) -> str:
        """Момент плюс (минус) календарные дни в поясе показа."""
        return self.moment(self.local(moment) + timedelta(days=int(days)))


def _add_months(at: datetime, months: int) -> datetime:
    year, month = divmod(at.month - 1 + months, 12)
    year, month = at.year + year, month + 1
    return at.replace(year=year, month=month, day=min(at.day, calendar.monthrange(year, month)[1]))


def seconds(since: datetime, until: datetime) -> float:
    """Секунды от `since` до `until` по абсолютному времени."""
    return until.timestamp() - since.timestamp()


def ceil_days(secs: float) -> int:
    return int(math.ceil(secs / float(DAY_S)))


__all__ = ["DAY_S", "Time", "ceil_days", "seconds"]

"""clock.py — часы модуля агента: момент в поясе хранения.

Модуль время сам не берёт — часы ему отдаёт сборка (как журналу действий и
исходам действий ядра): в тестах модуля они стоят, в прежнем процессе идут
поверх его же помощников времени, чтобы у обеих половин перехода был один
«сейчас». Пояс хранения постоянный, UTC+3: моменты в базе сравниваются
строками, и смена пояса показа не должна их сдвигать.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Final

from awgbot.proto.types import Moment

STORE_TZ: Final = timezone(timedelta(hours=3))


def _now() -> datetime:
    return datetime.now(STORE_TZ)


# конец периода вида `kind` от момента, плюс секунды: календарный сдвиг считает сборка
PeriodAdd = Callable[[datetime, str, int], datetime]


@dataclass(frozen=True)
class Clock:
    """`now` — текущий момент (с поясом; хранится в поясе хранения). `add_period` —
    календарный сдвиг на период подписки: месяц и год считаются в поясе показа
    установки, поэтому функцию отдаёт сборка; модулю без сроков она не нужна."""

    now: Callable[[], datetime] = _now
    add_period: PeriodAdd | None = None

    def parse(self, moment: str) -> datetime:
        """Момент хранения — в дату с поясом. Не разбирается — `ValueError`."""
        value = datetime.fromisoformat(moment)
        return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)

    def shift(self, at: datetime, kind: str, extra_seconds: int = 0) -> datetime:
        """Конец периода вида `kind`, начатого в `at`, плюс `extra_seconds`."""
        if self.add_period is None:
            raise RuntimeError("часам модуля не отдан календарный сдвиг периода")
        return self.add_period(at, kind, extra_seconds)

    def moment(self, at: datetime | None = None) -> Moment:
        """Момент строкой хранения: ISO 8601 до секунд со смещением пояса хранения."""
        value = self.now() if at is None else at
        return Moment(value.astimezone(STORE_TZ).isoformat(timespec="seconds"))

    def after(self, seconds: int) -> Moment:
        """Момент через `seconds` секунд от «сейчас» — срок кода."""
        return self.moment(self.now() + timedelta(seconds=seconds))

    def passed(self, moment: str) -> bool:
        """Момент хранения уже наступил. Не разбирается или не сравнивается с «сейчас» (момент
        без пояса) — считается наступившим: срок, который нельзя прочитать, не продлевает жизнь
        тому, что он ограничивал. Исключений не поднимает."""
        try:
            return datetime.fromisoformat(moment) <= self.now()
        except (TypeError, ValueError):
            return True

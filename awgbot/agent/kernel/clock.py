"""clock.py — часы модуля агента: момент в поясе хранения.

Модуль время сам не берёт — часы ему отдаёт сборка (как журналу действий и
исходам действий ядра): в тестах модуля они стоят, в прежнем процессе идут
поверх его же помощников времени, чтобы у обеих половин перехода был один
«сейчас». Пояс хранения постоянный, UTC+3: моменты в базе сравниваются
строками, и смена пояса показа не должна их сдвигать.

Рядом с «сейчас» — монотонные часы того же хоста: перевод часов их не касается, и возраст, отмеренный ими, от него не
зависит (`scheddue.Past`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Final

from awgbot.proto.types import Moment

STORE_TZ: Final = timezone(timedelta(hours=3))


def _now() -> datetime:
    return datetime.now(STORE_TZ)


@dataclass(frozen=True)
class Clock:
    """`now` — текущий момент (с поясом; хранится в поясе хранения). Календарный сдвиг
    периода подписки — правило модуля `subscription`, не часов. `monotonic` — монотонные часы, с."""

    now: Callable[[], datetime] = _now
    monotonic: Callable[[], float] = time.monotonic

    def parse(self, moment: str) -> datetime:
        """Момент хранения — в дату с поясом. Не разбирается — `ValueError`."""
        value = datetime.fromisoformat(moment)
        return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)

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

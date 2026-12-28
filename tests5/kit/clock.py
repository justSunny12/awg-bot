"""Подставные часы: время идёт только по слову теста.

`FakeClock().clock` — часы ядра (`kernel.clock.Clock`) над стоящим «сейчас»; `shift(minutes=5)`
двигает его вперёд; `monotonic` — монотонные часы над тем же «сейчас»; `turn(-600)` — перевод часов хоста:
монотонные его не видят. Назад время не идёт: тест,
который «отматывает» часы, проверяет то, чего у хоста не бывает (сдвиг назад — отказ теста, а не
тихая подмена).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from awgbot.agent.kernel.clock import STORE_TZ, Clock

# начало времени тестов: середина дня, не на границе суток и месяца
T0 = datetime(2026, 1, 15, 12, 0, 0, tzinfo=STORE_TZ)


class FakeClock:
    """Стоящие часы. `clock` — то, что получает модуль в `Base.clock`."""

    def __init__(self, start: datetime = T0) -> None:
        if start.tzinfo is None:
            raise ValueError("момент часов — с поясом")
        self._now = start
        self._turned = timedelta(0)
        self.clock = Clock(now=self.now, monotonic=self.monotonic)

    def now(self) -> datetime:
        return self._now

    def shift(self, **delta: float) -> datetime:
        """Сдвинуть «сейчас» вперёд (`timedelta(**delta)`); ответ — новое «сейчас»."""
        step = timedelta(**delta)
        if step < timedelta(0):
            raise ValueError("часы назад не идут")
        self._now = self._now + step
        return self._now

    def step_back(self, **delta: float) -> datetime:
        """Перевести часы назад (`timedelta(**delta)` > 0) — только тестам шага часов: прочим «сейчас» назад не
        идёт; ответ — новое «сейчас»."""
        step = timedelta(**delta)
        if step <= timedelta(0):
            raise ValueError("шаг назад — положительный")
        self._now = self._now - step
        return self._now

    def turn(self, seconds: float) -> datetime:
        """Перевести часы хоста (меньше нуля — назад): «сейчас» другое, монотонные часы идут, как шли."""
        step = timedelta(seconds=seconds)
        self._turned += step
        self._now += step
        return self._now

    def set(self, at: datetime) -> None:
        """Поставить «сейчас» на момент не раньше нынешнего."""
        if at.tzinfo is None:
            raise ValueError("момент часов — с поясом")
        if at < self._now:
            raise ValueError("часы назад не идут")
        self._now = at

    def moment(self) -> str:
        """«Сейчас» строкой хранения."""
        return self.clock.moment()

    def monotonic(self) -> float:
        """Монотонные часы над тем же «сейчас» (секунды от начала тестов) — модулю, которому сборка
        передаёт `monotonic`: срок ожидания идёт по `shift`, а не по настоящему времени."""
        return (self._now - self._turned - T0).total_seconds()


__all__ = ["FakeClock", "T0"]

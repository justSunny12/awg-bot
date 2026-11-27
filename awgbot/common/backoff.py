"""
backoff.py — разброс сроков сетевых задач: повтор, проба и опрос не по
расписанию (строго периодический запрос в сети выглядит маячком).

`jitter(base, frac)` — base ± frac равномерно (по умолчанию ± 40 %), один
вызов генератора: `random.uniform(1 − frac, 1 + frac)` (его подменяют тесты
через прежний модуль: `util.backoff.random` — это тот же модуль `random`
стандартной библиотеки, подмена его `uniform` видна и здесь); `rnd` — свой
источник [0, 1) (края разброса в тестах).
"""
from __future__ import annotations

import random
from typing import Callable


def jitter(base: float, frac: float = 0.4, rnd: Callable[[], float] | None = None) -> float:
    """base ± frac (равномерно): интервал пробы, повтор опроса — не по расписанию."""
    if rnd is None:
        return float(base) * random.uniform(1.0 - frac, 1.0 + frac)
    return float(base) * (1.0 - frac + 2.0 * frac * rnd())


__all__ = ["jitter"]

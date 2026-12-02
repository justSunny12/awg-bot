"""Часы стенда между процессами: «сейчас» мира — в файле, процессы ролей его только читают.

`WorldClock` — часы мира (наследник `FakeClock`): каждый `shift`/`set` и начальный момент записываются в файл заменой
целиком (`os.replace`), поэтому читатель видит либо прежний момент, либо новый, но не обрывок. `RoleClock` — часы
процесса роли над тем же файлом: `now()` читает файл, сами часы не двигаются — `shift`/`set` в процессе роли —
`AssertionError` (время двигает только мир; роль, которая двигает часы, — ошибка стенда). Назад часы не идут и здесь:
мир отказывает сдвигу назад до записи, а роль, увидевшая момент раньше уже виденного, — провал.

Пояс момента — постоянное смещение (`datetime.timezone`): строка ISO 8601 переносит его без потерь, а пояс с
правилами (`zoneinfo`) вернулся бы из строки другим объектом.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from tests5.kit import FakeClock
from tests5.kit.clock import T0


def _fixed(at: datetime) -> None:
    if not isinstance(at.tzinfo, timezone):
        raise ValueError("момент часов стенда — с постоянным смещением пояса")


class WorldClock(FakeClock):
    """Часы мира: те же `shift`/`set`, что у `FakeClock`, и запись момента в `path` после каждого."""

    def __init__(self, path: str | Path, start: datetime = T0) -> None:
        _fixed(start)
        super().__init__(start)
        self.path = Path(path)
        self._lock = threading.Lock()
        self._write()

    def _write(self) -> None:
        with self._lock:
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(self._now.isoformat())
            os.replace(tmp, self.path)

    def shift(self, **delta: float) -> datetime:
        got = super().shift(**delta)
        self._write()
        return got

    def set(self, at: datetime) -> None:
        _fixed(at)
        super().set(at)
        self._write()


class RoleClock(FakeClock):
    """Часы процесса роли: «сейчас» — из файла мира при каждом чтении."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._seen: datetime | None = None
        super().__init__(self._read())

    def _read(self) -> datetime:
        at = datetime.fromisoformat(self.path.read_text())
        if self._seen is not None and at < self._seen:
            raise AssertionError(f"часы мира пошли назад: {self._seen.isoformat()} → {at.isoformat()}")
        self._seen = at
        return at

    def now(self) -> datetime:
        return self._read()

    def monotonic(self) -> float:
        return (self.now() - T0).total_seconds()

    def shift(self, **delta: float) -> datetime:
        raise AssertionError("часы роли не двигаются: время двигает мир")

    def set(self, at: datetime) -> None:
        raise AssertionError("часы роли не двигаются: время двигает мир")


__all__ = ["RoleClock", "WorldClock"]

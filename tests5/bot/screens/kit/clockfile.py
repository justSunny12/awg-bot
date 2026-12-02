"""Часы стенда между процессами: «сейчас» мира — в файле, процессы ролей его только читают.

`WorldClock` — часы мира (наследник `FakeClock`): каждый `shift`/`set` и начальный момент записываются в файл заменой
целиком (`os.replace`), поэтому читатель видит либо прежний момент, либо новый, но не обрывок. `RoleClock` — часы
процесса роли над тем же файлом; сами часы не двигаются — `shift`/`set` в процессе роли — `AssertionError` (время
двигает только мир; роль, которая двигает часы, — ошибка стенда).

Роль спрашивает «сейчас» сотни раз за сценарий, а мир двигает часы редко: после каждой записи мир увеличивает номер
записи в общей памяти (`<файл>.seq`, `mmap`), и роль читает файл, только когда номер сменился. Номер растёт после
замены файла, а роль читает номер до файла — увидев новый номер, она читает уже новый момент; по времени изменения
файла так судить нельзя: его зерно грубее частоты записей, а номер inode после замены может вернуться. Назад часы не идут и здесь:
мир отказывает сдвигу назад до записи, а роль, увидевшая момент раньше уже виденного, — провал.

В файл момент ложится с постоянным смещением того же мгновения (`datetime.timezone`): строка ISO 8601 переносит
его без потерь, а пояс с правилами (`zoneinfo`) из строки не вернуть. Мир ставит часы и моментом в поясе с
правилами (эталоны 4.2.0 — время Екатеринбурга): у мира момент остаётся как есть, роль видит то же мгновение и то же
местное время со смещением этого мгновения.
"""
from __future__ import annotations

import mmap
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests5.kit import FakeClock
from tests5.kit.clock import T0


SEQ = 8                              # байт номера записи часов мира


def _seq(path: Path, *, write: bool) -> mmap.mmap:
    """Номер записи часов мира в общей памяти рядом с файлом момента. Файл номера не пересоздаётся: второй мир над
    тем же файлом продолжает тот же номер, и роль видит его запись."""
    fd = os.open(path.with_name(path.name + ".seq"), (os.O_RDWR | os.O_CREAT) if write else os.O_RDONLY, 0o600)
    try:
        if write and os.fstat(fd).st_size < SEQ:
            os.ftruncate(fd, SEQ)
        return mmap.mmap(fd, SEQ, access=mmap.ACCESS_WRITE if write else mmap.ACCESS_READ)
    finally:
        os.close(fd)


class WorldClock(FakeClock):
    """Часы мира: те же `shift`/`set`, что у `FakeClock`, и запись момента в `path` после каждого."""

    def __init__(self, path: str | Path, start: datetime = T0) -> None:
        super().__init__(start)
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seq = _seq(self.path, write=True)
        self._write()

    def _write(self) -> None:
        with self._lock:
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(self._now.astimezone(timezone(self._now.utcoffset() or timedelta(0))).isoformat())
            os.replace(tmp, self.path)
            self._seq[:SEQ] = (int.from_bytes(self._seq[:SEQ], "little") + 1).to_bytes(SEQ, "little")

    def shift(self, **delta: float) -> datetime:
        got = super().shift(**delta)
        self._write()
        return got

    def set(self, at: datetime) -> None:
        super().set(at)
        self._write()


class RoleClock(FakeClock):
    """Часы процесса роли: «сейчас» — из файла мира, перечитанного после каждой записи мира. `reads` — сколько
    раз файл прочитан."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.reads = 0
        self._map = _seq(self.path, write=False)
        self._mark = b""
        self._seen: datetime | None = None
        super().__init__(self._read())

    def _read(self) -> datetime:
        mark = bytes(self._map[:SEQ])                # номер — до файла: новый номер значит уже новый файл
        if mark == self._mark and self._seen is not None:
            return self._seen
        at = datetime.fromisoformat(self.path.read_text())
        self.reads += 1
        if self._seen is not None and at < self._seen:
            raise AssertionError(f"часы мира пошли назад: {self._seen.isoformat()} → {at.isoformat()}")
        self._seen, self._mark = at, mark
        return at

    def now(self) -> datetime:
        return self._read()

    def monotonic(self) -> float:
        return (self.now() - T0).total_seconds()

    def shift(self, **delta: float) -> datetime:
        raise AssertionError("часы роли не двигаются: время двигает мир")

    def set(self, at: datetime) -> None:
        raise AssertionError("часы роли не двигаются: время двигает мир")


__all__ = ["RoleClock", "SEQ", "WorldClock"]

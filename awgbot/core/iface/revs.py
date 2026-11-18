"""revs.py — отметки конфигов интерфейсов и слежение за правкой мимо службы хоста (`conf_wait`).

Отметка — отпечаток файла конфига целиком, с ключами (правка одного ключа руками тоже
видна); файла нет — своя отметка «нет файла». Служба хоста помнит в памяти процесса ход
отметок каждого интерфейса: какие она видела и какие дали её собственные записи. По нему
`foreign` (между отметкой вызывающего и нынешней была запись не её) и `known` (отметку
вызывающего она выдала в этой жизни процесса). После перезапуска хода нет — вызывающий
сверяется один раз, без события.

Своя запись помечается до записи файла (`own`): ожидающий, увидевший новую отметку в это
время, ждёт конца записи и не принимает её за чужую. Ожидание правки — событие каталога
конфигов (`core/os/watch.py`) и страховочная сверка отпечатка с шагом `CHECK_S`: событие
только будит, решает отпечаток; после правки — тишина `QUIET_S` (правка идёт не одним
`write`).
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Callable, Final, Iterator

from awgbot.core.iface.model import QUIET_S, ConfChange, ConfRev
from awgbot.core.os.watch import Watch

ABSENT: Final = "absent"                 # отметка «файла нет»: отпечатком она не бывает
HISTORY: Final = 64                      # отметок хода на интерфейс; старше — забыты (вызывающий — «не знаю»)
CHECK_S: Final = 1.0                     # шаг страховочной сверки отпечатка
OWN_WAIT_S: Final = 2.0                  # ожидающий ждёт конца своей записи не дольше


def rev_of(raw: bytes | None) -> ConfRev:
    return ConfRev(ABSENT if raw is None else hashlib.sha256(raw).hexdigest())


class _Track:
    def __init__(self) -> None:
        self.log: deque[tuple[str, bool]] = deque(maxlen=HISTORY)   # (отметка, своя ли запись) по порядку
        self.writing = 0


class Revs:
    def __init__(self, read: Callable[[str], bytes | None], folder: str, *,
                 clock: Callable[[], float] = time.monotonic, scale: float = 1.0) -> None:
        """`read(iface)` — файл конфига интерфейса байтами (нет — `None`); `folder` — каталог
        конфигов, за которым ставится наблюдение; `scale` — множитель своих ожиданий."""
        self._read: Final = read
        self._folder: Final = folder
        self._clock: Final = clock
        self._scale: Final = scale
        self._cond: Final = threading.Condition()
        self._tracks: dict[str, _Track] = {}

    # ── своя запись ─────────────────────────────────────────────────────────
    @contextmanager
    def own(self, iface: str) -> Iterator[None]:
        """Своя запись конфига: до неё — пометка, после — отметка записанного в ход как своя."""
        with self._cond:
            track = self._track(iface)
            self._observe(iface, track, self._rev(iface))         # что лежало до записи (и чужое тоже)
            track.writing += 1
        try:
            yield
        finally:
            with self._cond:
                track.writing -= 1
                rev = self._rev(iface)
                if not track.log or track.log[-1][0] != rev:
                    track.log.append((rev, True))
                self._cond.notify_all()

    # ── длинное чтение ──────────────────────────────────────────────────────
    def wait(self, iface: str, seen: str | None, seconds: float) -> ConfChange:
        with Watch(self._folder, {f"{iface}.conf"}, clock=self._clock) as watch:
            now = self._settled(iface)
            if seen is None or now != seen or not self._known(iface, seen):
                return self._answer(iface, seen, now)
            deadline = self._clock() + seconds
            while True:
                left = deadline - self._clock()
                if left <= 0:
                    return self._answer(iface, seen, now)
                watch.wait(min(left, CHECK_S * self._scale))
                now = self._settled(iface)
                if now == seen:
                    continue
                # правка: тишина — новые отметки продлевают её, но не дальше срока
                while True:
                    quiet = min(QUIET_S * self._scale, max(0.0, deadline - self._clock()))
                    if quiet <= 0:
                        break
                    watch.wait(quiet)
                    again = self._settled(iface)
                    if again == now:
                        break
                    now = again
                return self._answer(iface, seen, now)

    def _settled(self, iface: str) -> str:
        """Нынешняя отметка, когда своей записи нет (идёт — дождаться её конца, не дольше
        `OWN_WAIT_S`); новая отметка без своей записи — в ход как чужая."""
        with self._cond:
            track = self._track(iface)
            self._cond.wait_for(lambda: track.writing == 0, timeout=OWN_WAIT_S * self._scale)
            if track.writing:
                return track.log[-1][0] if track.log else self._rev(iface)
            rev = self._rev(iface)
            self._observe(iface, track, rev)
            return rev

    def _answer(self, iface: str, seen: str | None, now: str) -> ConfChange:
        with self._cond:
            track = self._track(iface)
            at = _last(track, seen) if seen is not None else None
            if at is None:
                return ConfChange(ConfRev(now), foreign=True, known=False)
            foreign = any(not ours for _rev, ours in list(track.log)[at + 1:])
            return ConfChange(ConfRev(now), foreign=foreign, known=True)

    def _known(self, iface: str, seen: str) -> bool:
        with self._cond:
            return _last(self._track(iface), seen) is not None

    def _observe(self, iface: str, track: _Track, rev: str) -> None:
        if not track.log or track.log[-1][0] != rev:
            track.log.append((rev, False if track.log else True))

    def _rev(self, iface: str) -> str:
        return rev_of(self._read(iface))

    def _track(self, iface: str) -> _Track:
        track = self._tracks.get(iface)
        if track is None:
            track = self._tracks[iface] = _Track()
        return track


def _last(track: _Track, rev: str) -> int | None:
    for i in range(len(track.log) - 1, -1, -1):
        if track.log[i][0] == rev:
            return i
    return None


__all__ = ["ABSENT", "HISTORY", "CHECK_S", "rev_of", "Revs"]

"""applylock.py — замок обвязки шлюза: тот же flock, что берёт скрипт обвязки на свой
прогон (`/run/awg-gw-apply.lock`), в руках core.

Транзакция аплинка — несколько прогонов скрипта (ключи признания в юните,
`--uplink`, проба рукопожатия у агента, `--uplink-commit`/`--uplink-revert`):
прогон юнита на загрузке иначе мог бы прочитать юнит до транзакции и записать
его после неё со старыми ключами. Прежде замок на всё это держал агент и
говорил скрипту `AWG_GW_LOCK_HELD=1`; скрипт исполняет core — значит и замок
у него: `hold()` берёт его на транзакцию, `release()` отпускает; обрыв агента
посреди транзакции не оставляет замок навсегда — предельный срок удержания
(`HOLD_MAX_S`) отпускает его с записью в журнал. Короткая правка юнита
(`with lock.brief(wait)`) берёт замок на себя, если он не в руках идущей
транзакции этого же core; идёт своя транзакция — действие идёт под её замком,
и `release()` ждёт, пока такие действия кончатся. Файл замка — 0600: скрипт
обвязки берёт тот же flock от root, чужому пользователю хоста он не открыт.
"""
from __future__ import annotations

import fcntl
import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Callable, Final, Iterator

from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

PATH: Final = "/run/awg-gw-apply.lock"
HOLD_MAX_S: Final = 900.0                  # дольше транзакция аплинка не живёт: начало — до 2 минут, проба — минута, итог — до 90 с
BORROW_WAIT_S: Final = 120.0               # release ждёт короткие действия под замком транзакции не дольше


class ApplyLock:
    def __init__(self, path: str = PATH, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._path: Final = path
        self._clock: Final = clock
        self._guard: Final = threading.Lock()
        self._idle: Final = threading.Condition(self._guard)
        self._borrowed = 0                         # коротких действий под замком идущей транзакции
        self._local: Final = threading.local()     # вложенный brief того же потока замок второй раз не берёт
        self._fd: int | None = None
        self._since = 0.0
        self._timer: threading.Timer | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def hold(self, wait: float) -> None:
        """Взять замок на транзакцию; не дождались за `wait` с — `busy`;
        транзакция уже идёт — `busy{why: ours}`."""
        with self._guard:
            if self._fd is not None:
                raise ApiError("busy", {"why": "ours"})
            self._fd = self._take(wait)
            self._since = self._clock()
            self._timer = threading.Timer(HOLD_MAX_S, self._expire)
            self._timer.daemon = True
            self._timer.start()

    def release(self) -> bool:
        """Отпустить замок транзакции; не держали — False."""
        with self._guard:
            if self._fd is None:
                return False
            self._idle.wait_for(lambda: self._borrowed == 0, timeout=BORROW_WAIT_S)
            self._drop()
            return True

    @contextmanager
    def brief(self, wait: float) -> Iterator[None]:
        """Замок на одно действие (правка юнита): идёт своя транзакция — она его
        уже держит, иначе берём и отпускаем."""
        if getattr(self._local, "depth", 0) > 0:   # уже под замком этого потока (итог транзакции правит юнит)
            yield
            return
        with self._guard:
            ours = self._fd is not None
            if ours:
                self._borrowed += 1
        self._local.depth = 1
        try:
            yield from self._brief(ours, wait)
        finally:
            self._local.depth = 0

    def _brief(self, ours: bool, wait: float) -> Iterator[None]:
        if ours:                                   # не под _guard: hold/release соседних вызовов не ждут действие
            try:
                yield
            finally:
                with self._guard:
                    self._borrowed -= 1
                    self._idle.notify_all()
            return
        fd = self._take(wait)
        try:
            yield
        finally:
            os.close(fd)

    def _take(self, wait: float) -> int:
        try:
            fd = os.open(self._path, os.O_WRONLY | os.O_CREAT, 0o600)
        except OSError as e:
            raise ApiError("failed", {"why": "lock", "os": str(e)[:120]}) from None
        try:
            os.fchmod(fd, 0o600)                   # файл мог создать скрипт юнита с правами по умолчанию
        except OSError:
            pass
        deadline = self._clock() + max(0.0, wait)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if self._clock() >= deadline:
                    os.close(fd)
                    raise ApiError("busy", {"why": "script", "seconds": int(wait)}) from None
                time.sleep(min(1.0, max(0.05, deadline - self._clock())))

    def _drop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._fd is not None:
            os.close(self._fd)                     # закрытие снимает flock
            self._fd = None

    def _expire(self) -> None:
        with self._guard:
            if self._fd is None:
                return
            log.warning("замок обвязки шлюза держался %d с без конца транзакции — отпускаю", int(HOLD_MAX_S))
            self._drop()

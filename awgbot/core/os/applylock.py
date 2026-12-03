"""applylock.py — замок обвязки шлюза: тот же flock, что берёт скрипт обвязки на свой
прогон (`/run/awg-gw-apply.lock`), в руках службы хоста.

Транзакция аплинка — несколько прогонов скрипта (ключи признания в юните,
`--uplink`, проба рукопожатия у агента, `--uplink-commit`/`--uplink-revert`):
прогон юнита на загрузке иначе мог бы прочитать юнит до транзакции и записать
его после неё со старыми ключами. Прежде замок на всё это держал агент и
говорил скрипту `AWG_GW_LOCK_HELD=1`; скрипт исполняет служба хоста — значит и замок
у него: `hold()` берёт его на транзакцию, `release()` отпускает; обрыв агента
посреди транзакции не оставляет замок навсегда — предельный срок удержания
(`HOLD_MAX_S`) отпускает его с записью в журнал.

Три вида удержания:
- транзакция (`hold`/`release`) — замок на все её шаги;
- короткая правка строк юнита (`with lock.brief(wait)`) — берёт замок на себя, а идёт
  своя транзакция (или начинается и успела взять его, пока правка ждала) — правка идёт
  под её замком: ключи признания в юнит кладёт сама транзакция, и правка юнита агентом
  между её шагами — та же правка того же файла;
- прогон скрипта обвязки вне транзакции (`with lock.alone(wait)`: конфиг линка,
  сопряжение, полная обвязка после него) — только свой flock: идущая транзакция его
  держит, и прогон ждёт её конца, как прежде ждал сам скрипт (`flock -w`). Под замком
  транзакции такой прогон не идёт: он переподнял бы линк посреди пробы аплинка.

`release()` при идущих коротких правках их не ждёт (итог транзакции обязан
уложиться в срок операции) и flock под ними не снимает: замок переходит к
ним, файл закрывает последняя. Ожидание flock транзакцией внутренний замок объекта
не держит: короткая правка соседнего потока ждёт не дольше своего срока. Файл замка —
0600: скрипт обвязки берёт тот же flock от root, чужому пользователю хоста он не открыт.
"""
from __future__ import annotations

import fcntl
import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Callable, Final, Iterator

from awgbot.core.os.host import errno_word
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

PATH: Final = "/run/awg-gw-apply.lock"
# Дольше транзакция аплинка не живёт. Её сроки — в `core/link/gw.py`: начало целиком (ожидание
# замка до `UPLINK_WAIT_MAX`, строки юнита, скрипт в остатке) — в бюджете `BEGIN_S`, до 115 с; затем
# проба рукопожатия у агента; итог — скрипт до `UPLINK_END_S` (90 с) и строки юнита. Это минуты, предел —
# с кратным запасом: он для агента, оборвавшегося посреди транзакции, а не для медленной транзакции
HOLD_MAX_S: Final = 900.0
POLL_S: Final = 1.0                        # шаг повторной попытки flock, пока его держит другой


class ApplyLock:
    def __init__(self, path: str = PATH, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._path: Final = path
        self._clock: Final = clock
        self._guard: Final = threading.Lock()
        self._idle: Final = threading.Condition(self._guard)
        self._borrowed = 0                         # коротких действий под замком идущей транзакции
        self._leaving = False                      # транзакция кончилась, замок доживает у коротких действий
        self._taking = False                       # транзакция ждёт flock (внутренний замок при этом свободен)
        self._local: Final = threading.local()     # вложенный brief того же потока замок второй раз не берёт
        self._fd: int | None = None
        self._since = 0.0
        self._timer: threading.Timer | None = None

    @property
    def held(self) -> bool:
        """Замок в руках идущей транзакции (доживающий у коротких действий — уже нет)."""
        return self._fd is not None and not self._leaving

    def hold(self, wait: float) -> None:
        """Взять замок на транзакцию; не дождались за `wait` с — `busy`;
        транзакция уже идёт или начинается — `busy{why: ours}`. Замок прежней транзакции
        доживает у коротких действий — ждём их в счёт того же `wait`."""
        deadline = self._clock() + max(0.0, wait)
        with self._guard:
            if (self._fd is not None and not self._leaving) or self._taking:
                raise ApiError("busy", {"why": "ours"})
            if not self._idle.wait_for(lambda: self._fd is None, timeout=max(0.0, wait)) or self._taking:
                raise ApiError("busy", {"why": "ours"})
            self._taking = True
        try:
            fd = self._take(max(0.0, deadline - self._clock()))   # flock ждём без внутреннего замка
        except BaseException:
            with self._guard:
                self._taking = False
                self._idle.notify_all()
            raise
        with self._guard:
            self._taking = False
            self._fd = fd
            self._since = self._clock()
            self._timer = threading.Timer(HOLD_MAX_S, self._expire)
            self._timer.daemon = True
            self._timer.start()
            self._idle.notify_all()

    def release(self) -> bool:
        """Отпустить замок транзакции; не держали — False. Под замком ещё идут
        короткие действия — он переходит к ним (см. шапку): файл закроет последнее."""
        with self._guard:
            if self._fd is None or self._leaving:
                return False
            if self._borrowed > 0:
                self._leaving = True
                return True
            self._drop()
            self._idle.notify_all()
            return True

    @contextmanager
    def brief(self, wait: float) -> Iterator[None]:
        """Замок на одно действие (правка юнита): идёт своя транзакция — она его
        уже держит, иначе берём и отпускаем."""
        if getattr(self._local, "depth", 0) > 0:   # уже под замком этого потока (итог транзакции правит юнит)
            yield
            return
        with self._guard:
            ours = self._borrow()
        self._local.depth = 1
        try:
            if ours:
                yield from self._under_txn()
                return
            fd = self._take(wait, borrow=True)
            if fd is None:                         # пока ждали, замок взяла своя транзакция — под ней
                yield from self._under_txn()
                return
            try:
                yield
            finally:
                os.close(fd)
        finally:
            self._local.depth = 0

    @contextmanager
    def alone(self, wait: float) -> Iterator[None]:
        """Замок на прогон скрипта обвязки вне транзакции: только свой flock. Идёт
        транзакция — ждём её конца в счёт `wait`; не дождались — `busy{why: script}`."""
        fd = self._take(wait)
        if fd is None:                             # без `borrow` не бывает
            raise ApiError("busy", {"why": "script", "seconds": int(wait)})
        try:
            yield
        finally:
            os.close(fd)

    def _borrow(self) -> bool:
        """Под `_guard`: замок у идущей транзакции — действие идёт под ним (счёт коротких).
        Отпущенный транзакцией (доживает у коротких) не занимается: иначе новые правки держали бы
        его без конца, и следующая транзакция не дождалась бы его в свой срок."""
        if self._fd is None or self._leaving:
            return False
        self._borrowed += 1
        return True

    def _under_txn(self) -> Iterator[None]:
        try:                                       # не под _guard: hold/release соседних вызовов не ждут действие
            yield
        finally:
            with self._guard:
                self._borrowed -= 1
                if self._leaving and self._borrowed == 0:
                    self._drop()                   # транзакция кончилась раньше: замок доживал у нас
                self._idle.notify_all()

    def _take(self, wait: float, *, borrow: bool = False) -> int | None:
        """Свой flock за `wait` с; не дождались — `busy{why: script}`. `borrow` — пока ждём,
        замок взяла своя транзакция: действие пойдёт под ней (`None`, счёт коротких уже учтён)."""
        try:
            fd = os.open(self._path, os.O_WRONLY | os.O_CREAT, 0o600)
        except OSError as e:
            raise ApiError("failed", {"why": "lock", "detail": errno_word(e)}) from None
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
                if borrow:
                    with self._guard:
                        if self._borrow():
                            os.close(fd)
                            return None
                if self._clock() >= deadline:
                    os.close(fd)
                    raise ApiError("busy", {"why": "script", "seconds": int(wait)}) from None
                time.sleep(min(POLL_S, max(0.05, deadline - self._clock())))

    def _drop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._fd is not None:
            os.close(self._fd)                     # закрытие снимает flock
            self._fd = None
        self._leaving = False

    def _expire(self) -> None:
        with self._guard:
            if self._fd is None:
                return
            log.warning("замок обвязки шлюза держался %d с без конца транзакции — отпускаю", int(HOLD_MAX_S))
            self._drop()
            self._idle.notify_all()

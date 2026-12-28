"""watch.py — ожидание правки в каталоге: событие ядра (inotify) либо сверка отметок файлов.

Длинное чтение «жди правки» (`iface.conf_wait`) ждёт повода, не опрашивая файл каждую долю
секунды: на Linux — событием каталога (создание, запись, переименование, удаление),
без inotify (не Linux, лимит наблюдателей исчерпан) — сверкой отметок файлов каталога
(`mtime_ns`, размер, inode) с шагом `POLL_S`. Оба пути отвечают одинаково: была ли правка
до срока. Отметку самого содержимого (отпечаток файла) вызывающий сверяет сам —
наблюдение только будит его.

Начало остановки службы хоста (`wake`) тоже будит ожидание — ответом «правки не было»:
длинное чтение остановленного агента иначе держало бы остановку до своего срока.

Наблюдение ставится до того, как вызывающий читает нынешнее состояние (`with Watch(…)`):
правка между чтением и ожиданием иначе прошла бы мимо.
"""
from __future__ import annotations

import ctypes
import logging
import os
import select
import struct
import sys
import threading
import time
from typing import Callable, Collection, Final

from awgbot.core.os.halt import Halt

log = logging.getLogger("awgbot.core")

POLL_S: Final = 0.5                    # шаг сверки отметок без inotify
_IN_MASK: Final = 0x2 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400   # MODIFY CLOSE_WRITE MOVED_FROM/TO CREATE DELETE DELETE_SELF
_IN_NONBLOCK: Final = 0o4000
_IN_CLOEXEC: Final = 0o2000000
_EVENT: Final = struct.Struct("iIII")   # wd, mask, cookie, len
# имя glibc на x86_64 и aarch64; процесс с ней уже слинкован, загрузка отдаёт ту же библиотеку.
# Поиск через ctypes.util на каждый вызов запускает ldconfig, а без его ответа — компилятор и линковщик
_LIBC: Final = "libc.so.6"

_lib: ctypes.CDLL | None = None         # открытая библиотека — на процесс: ожидание агент зовёт циклом


def _libc() -> ctypes.CDLL | None:
    """Библиотека с вызовами inotify; нет её — `None`, и следующее ожидание спросит снова:
    запомненный отказ оставил бы сверку отметок до перезапуска службы хоста."""
    global _lib
    if _lib is not None:
        return _lib
    if not sys.platform.startswith("linux"):
        return None
    try:
        lib = ctypes.CDLL(_LIBC, use_errno=True)
        lib.inotify_init1.argtypes = [ctypes.c_int]
        lib.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
    except (OSError, AttributeError):
        return None
    _lib = lib                                             # уже с типами: соседний поток берёт её готовой
    return lib


# каталоги, о наблюдении за которыми без inotify журнал уже сказал: длинное чтение агент зовёт
# циклом (раз в полминуты на интерфейс), и строка на каждое ожидание — сотни строк в час об одном
_missed: set[str] = set()
_missed_lock = threading.Lock()


def _first_miss(folder: str) -> bool:
    """Наблюдение за `folder` идёт без inotify впервые за жизнь процесса."""
    with _missed_lock:
        if folder in _missed:
            return False
        _missed.add(folder)
        return True


class Watch:
    """Наблюдение за каталогом `folder` (только за именами `names`, если названы)."""

    def __init__(self, folder: str, names: Collection[str] | None = None, *,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 wake: Halt | None = None) -> None:
        self._folder: Final = folder
        self._wake: Final = wake
        self._names: Final = frozenset(names) if names is not None else None
        self._clock: Final = clock
        self._sleep: Final = sleep
        self._fd: int | None = None
        self._stamps: dict[str, tuple[int, int, int]] = {}

    def __enter__(self) -> "Watch":
        lib = _libc()
        if lib is not None:
            fd = lib.inotify_init1(_IN_NONBLOCK | _IN_CLOEXEC)
            if fd >= 0 and lib.inotify_add_watch(fd, os.fsencode(self._folder), _IN_MASK) >= 0:
                self._fd = fd
            elif fd >= 0:
                os.close(fd)
            if self._fd is None and _first_miss(self._folder):
                log.warning("наблюдение за %s без inotify (%s): сверка отметок", self._folder,
                            os.strerror(ctypes.get_errno()))
        self._stamps = self._scan()
        return self

    def __exit__(self, *exc: object) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def wait(self, seconds: float, *, quiet: float = 0.0) -> bool:
        """Ждать правку до `seconds`; после первой — тишины `quiet` (правка идёт не одной
        записью), в счёт того же срока. `True` — правка была."""
        deadline = self._clock() + max(0.0, seconds)
        if not self._next(deadline):
            return False
        while quiet > 0:                                   # тишина: новые события продлевают её до срока
            if not self._next(min(deadline, self._clock() + quiet)):
                break
        return True

    def _next(self, deadline: float) -> bool:
        while True:
            left = deadline - self._clock()
            if left <= 0:
                return False
            if self._fd is not None:
                fds = [self._fd] if self._wake is None else [self._fd, self._wake.fileno()]
                ready, _, _ = select.select(fds, [], [], left)
                if self._wake is not None and self._wake.is_set():
                    return False
                if self._fd in ready and self._drain():
                    return True
                continue
            if self._wake is None:
                self._sleep(min(POLL_S, left))
            elif self._wake.wait(min(POLL_S, left)):
                return False
            now = self._scan()
            if now != self._stamps:
                self._stamps = now
                return True

    def _drain(self) -> bool:
        """Прочитать накопленные события; было ли среди них наше имя."""
        assert self._fd is not None
        hit = False
        while True:
            try:
                raw = os.read(self._fd, 64 * 1024)
            except BlockingIOError:
                return hit
            if not raw:
                return hit
            at = 0
            while at + _EVENT.size <= len(raw):
                _wd, _mask, _cookie, size = _EVENT.unpack_from(raw, at)
                name = raw[at + _EVENT.size:at + _EVENT.size + size].rstrip(b"\0").decode("utf-8", "replace")
                at += _EVENT.size + size
                if self._names is None or not name or name in self._names:
                    hit = True

    def _scan(self) -> dict[str, tuple[int, int, int]]:
        out: dict[str, tuple[int, int, int]] = {}
        try:
            names = os.listdir(self._folder)
        except OSError:
            return out
        for name in names:
            if self._names is not None and name not in self._names:
                continue
            try:
                st = os.stat(os.path.join(self._folder, name), follow_symlinks=False)
            except OSError:
                continue
            out[name] = (st.st_mtime_ns, st.st_size, st.st_ino)
        return out


__all__ = ["POLL_S", "Watch"]

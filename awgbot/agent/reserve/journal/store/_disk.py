"""_disk.py — файлы каталога сегментов: атомарная запись с fsync и каталог другого пользователя без доверия к нему.

Журнал гостя на его диске пишет сам гость от своего пользователя, а читают и снимают его процессы от root
(процесс открытия, агент резерва). По именам путей подложенная гостем ссылка увела бы снятие в чужой каталог, а
канал или устройство на месте сегмента повесили бы чтение, огромный файл — съел бы память. Поэтому каталог
открывается без следования ссылке (ссылка или не каталог — его будто нет: читается пустым, снимать нечего; строкой
журнала), перечень, чтение и удаление — относительно его дескриптора; читается только обычный файл — без
следования ссылке, не блокируясь, не длиннее `FILE_MAX`. Писать туда не должен никто, кроме хозяина: запись в этом
режиме отказывает `PermissionError`.
"""
from __future__ import annotations

import errno
import logging
import os
import stat
import tempfile
import threading
from pathlib import Path
from typing import Final

log = logging.getLogger("awgbot.reserve.journal")

# Предел одного файла. Сегмент событий пишется до SEG_MAX и дописки сверх него, а сегмент эпохи и файл пачек
# счётчиков своего предела не имеют: потолок — как у пакета пары (16 МБ), его база гостя тоже не переходит.
FILE_MAX: Final = 16 * 1024 * 1024

_DIR_FLAGS: Final = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)

_told: set[tuple[str, str]] = set()
_told_lock: Final = threading.Lock()


def _tell(path: Path, what: str) -> None:
    """Строка журнала один раз на (путь, что): каталог читается каждые несколько секунд."""
    with _told_lock:
        if (str(path), what) in _told:
            return
        _told.add((str(path), what))
    log.warning("журнал гостя на диске: %s — %s", path, what)


# ── свой каталог ─────────────────────────────────────────────────────────────
def fsync_dir(d: Path) -> None:
    """Подмена имени живёт в каталоге: без его fsync при потере питания файл мог вернуться прежним (или пропасть,
    если был новым)."""
    try:
        dfd = os.open(str(d), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass                                              # ФС без fsync каталога — данные уже на месте
    finally:
        os.close(dfd)


def write_atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Свой временный файл рядом (0600 с первого байта, своё имя на каждый вызов), fsync, права, подмена, fsync
    каталога: сбой оставляет прежний файл целым."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(path.parent)


# ── чужой каталог ────────────────────────────────────────────────────────────
def open_dir(path: Path) -> int | None:
    """Дескриптор каталога без следования ссылке; нет каталога, ссылка или не каталог — `None` (последние два —
    строкой журнала). Прочие отказы — `OSError` (каталог есть, а не читается)."""
    try:
        return os.open(str(path), _DIR_FLAGS)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):   # ссылка (EMLINK — так на части BSD)
            _tell(path, "не каталог или ссылка — читается пустым, снимать нечего")
            return None
        raise


def names(fd: int) -> list[str]:
    return os.listdir(fd)


def read(fd: int, dirpath: Path, name: str, limit: int = FILE_MAX) -> bytes | None:
    """Содержимое обычного файла каталога; ссылка, канал, устройство, больше предела или не читается — `None`."""
    try:
        f = os.open(name, _FILE_FLAGS, dir_fd=fd)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.EMLINK):
            _tell(dirpath / name, "ссылка вместо файла — не читается")
        return None
    try:
        st = os.fstat(f)
        if not stat.S_ISREG(st.st_mode):
            _tell(dirpath / name, "не обычный файл — не читается")
            return None
        if st.st_size > limit:
            _tell(dirpath / name, f"больше {limit} байт — не читается")
            return None
        chunks: list[bytes] = []
        left = limit + 1
        while left > 0:
            got = os.read(f, min(left, 1 << 20))
            if not got:
                break
            chunks.append(got)
            left -= len(got)
        data = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(f)
    if len(data) > limit:                                 # вырос, пока читали
        _tell(dirpath / name, f"больше {limit} байт — не читается")
        return None
    return data


def lstat(fd: int, name: str) -> os.stat_result | None:
    """Сведения об имени каталога без следования ссылке — только обычного файла; иначе `None`."""
    try:
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def unlink(fd: int, name: str) -> None:
    """Удалить имя в каталоге (ссылку — саму ссылку, не цель)."""
    try:
        os.unlink(name, dir_fd=fd)
    except OSError:
        pass


def refused(path: Path) -> OSError:
    return PermissionError(errno.EPERM, "чужой каталог журнала только читается и снимается", str(path))


__all__ = ["FILE_MAX", "fsync_dir", "lstat", "names", "open_dir", "read", "refused", "unlink", "write_atomic"]

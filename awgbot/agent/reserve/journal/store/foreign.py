"""
foreign.py — часть пакета rsvjrn (см. __init__): каталог журнала, который
принадлежит другому пользователю, — чтение и снятие без доверия к нему.

Журнал гостя на его диске пишет сам гость от своего пользователя, а читают и
снимают его процессы от root: процесс открытия (сборка базы гостя) и бот
резерва (журнал с диска основе, снятие на возврате). По именам путей
подложенная гостем ссылка увела бы снятие в чужой каталог, а канал или
устройство на месте сегмента повесили бы чтение, огромный файл — съел бы
память. Поэтому каталог открывается без следования ссылке (ссылка или не
каталог — его будто нет: читается пустым, снимать нечего; строкой журнала),
перечень, чтение и удаление — относительно его дескриптора; читается только
обычный файл — без следования ссылке, не блокируясь, не длиннее FILE_MAX.
Писать туда root не должен: запись в этом режиме отказывает (segments.Store).
"""
from __future__ import annotations

import errno
import logging
import os
import stat
from pathlib import Path

log = logging.getLogger("awgbot.rsvjrn")

# Предел одного файла. Сегмент событий пишется до SEG_MAX (1 МБ) и дописки сверх него, а сегмент эпохи
# (put_epoch) и файл пачек счётчиков своего предела не имеют: потолок — как у пакета пары (16 МБ), его
# база гостя тоже не переходит. Больше — не читается (строкой журнала).
FILE_MAX = 16 * 1024 * 1024

_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)

_told: set[tuple[str, str]] = set()


def _tell(path: Path, what: str, detail: str = "") -> None:
    """Строка журнала один раз на (путь, что): st собирается раз в 5 с."""
    if (str(path), what) in _told:
        return
    _told.add((str(path), what))
    log.warning("журнал гостя на диске: %s — %s%s", path, what, f" ({detail})" if detail else "")


def open_dir(path: Path) -> int | None:
    """Дескриптор каталога `path` без следования ссылке; нет каталога, ссылка или не каталог — None
    (последние два — строкой журнала). Прочие отказы — OSError (каталог есть, а не читается)."""
    try:
        return os.open(str(path), _DIR_FLAGS)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):   # ссылка (EMLINK — так на части BSD)
            _tell(path, "не каталог или ссылка — читается пустым, снимать нечего", e.strerror or "")
            return None
        raise


def names(fd: int) -> list[str]:
    return os.listdir(fd)


def read(fd: int, dirpath: Path, name: str, limit: int | None = None) -> bytes | None:
    """Содержимое обычного файла `name` каталога; ссылка, канал, устройство, больше предела или не
    читается — None (ссылка, не обычный файл и предел — строкой журнала)."""
    limit = FILE_MAX if limit is None else int(limit)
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
        chunks, left = [], limit + 1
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
    """Сведения об имени каталога без следования ссылке — только обычного файла; иначе None."""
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
    return PermissionError(errno.EPERM, "журнал чужого каталога только читается и снимается", str(path))

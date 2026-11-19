"""files.py — запись в хранилище гостя и чтение с его диска без следования ссылкам.

Хранилище пишет процесс от root, а каталоги потом принадлежат пользователю гостевого экземпляра: путь идёт по
дескрипторам каталогов с `O_NOFOLLOW`, каталоги заводятся 0700, файл — 0600 с первого байта, временным именем рядом и
заменой (`rename`) с fsync файла и каталога. Имя — относительный путь из сегментов `[A-Za-z0-9_.-]` без `..`
(имена называет только сам процесс). Диск гостя (`rep.bin`) читается как данные: ссылка на месте файла, канал,
устройство или больше предела — `OSError`.
"""
from __future__ import annotations

import os
import re
import secrets
import stat
from typing import Final

_SEGMENT: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}")
_DIR: Final = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_READ: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)


def _segments(name: str) -> list[str]:
    parts = name.split("/")
    if not parts or any(not _SEGMENT.fullmatch(p) or p in (".", "..") for p in parts):
        raise ValueError("имя файла хранилища не по форме")
    return parts


def _walk(root: str, dirs: list[str], *, make: bool) -> int:
    fd = os.open(root, _DIR)
    try:
        for d in dirs:
            if make:
                try:
                    os.mkdir(d, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            nxt = os.open(d, _DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def write(root: str, name: str, data: bytes, mode: int = 0o600) -> None:
    """Файл хранилища целиком: атомарно, с fsync; прежний на месте при сбое."""
    *dirs, leaf = _segments(name)
    fd = _walk(root, dirs, make=True)
    tmp = f".{leaf}.{secrets.token_hex(4)}.tmp"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), mode,
                      dir_fd=fd)
        try:
            view = memoryview(data)
            while view:
                n = os.write(out, view)
                view = view[n:]
            os.fsync(out)
        finally:
            os.close(out)
        os.replace(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=fd)
        except OSError:
            pass
        raise
    finally:
        os.close(fd)


def drop(root: str, name: str) -> None:
    """Файл хранилища прочь; нет его — ничего."""
    *dirs, leaf = _segments(name)
    try:
        fd = _walk(root, dirs, make=False)
    except FileNotFoundError:
        return
    try:
        os.unlink(leaf, dir_fd=fd)
    except FileNotFoundError:
        pass
    finally:
        os.close(fd)


def fresh(root: str, allowed: frozenset[str]) -> bool:
    """В корне хранилища только пустые каталоги из `allowed` (свежее монтирование)."""
    with os.scandir(root) as it:
        for entry in it:
            if entry.name not in allowed or not entry.is_dir(follow_symlinks=False):
                return False
            with os.scandir(entry.path) as inner:
                if next(inner, None) is not None:
                    return False
    return True


def read_data(path: str, limit: int) -> bytes:
    """Обычный файл целиком без следования ссылке; нет его — `FileNotFoundError`, не обычный файл или больше
    `limit` — `OSError`."""
    fd = os.open(path, _READ)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            raise OSError("не обычный файл или больше предела")
        chunks: list[bytes] = []
        got = 0
        while True:
            piece = os.read(fd, 1 << 20)
            if not piece:
                break
            got += len(piece)
            if got > limit:
                raise OSError("больше предела")
            chunks.append(piece)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_size(path: str) -> int:
    """Размер обычного файла без следования ссылке; не обычный файл — `OSError`."""
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise OSError("не обычный файл")
    return int(st.st_size)


__all__ = ["drop", "fresh", "read_data", "read_size", "write"]

"""_files.py — файлы модуля backups на диске: запись с правами 0600 с первого байта, чтение без ссылок,
уборка без отказа.

Каталог копий и каталог данных агента — каталоги своего процесса (агент пишет их сам, служба хоста их
только проверяет и читает). Файл копии и отложенный файл несут ключи: права 0600 ставятся до первого
байта, запись — во временный файл рядом и подмена (обрыв посреди записи не оставляет половину копии
под именем копии).
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_private(path: Path, data: bytes) -> None:
    """Атомарно, 0600 с первого байта; каталога нет — заводится (0700)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        remove(Path(tmp))
        raise


def read(path: Path) -> bytes:
    with path.open("rb") as f:
        return f.read()


def open_read(path: Path) -> int:
    """Дескриптор на чтение; ссылка на месте файла — отказ (`OSError`)."""
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


def remove(path: Path) -> None:
    """Убрать; нет файла или не убирается — ничего."""
    try:
        path.unlink()
    except OSError:
        pass


def age(path: Path, now: float) -> float | None:
    """Сколько секунд файлу по времени изменения; нет файла — `None`."""
    try:
        return now - path.stat().st_mtime
    except OSError:
        return None


__all__ = ["age", "open_read", "read", "remove", "write_private"]

"""fdio.py — содержимое, которое агент и бот передают друг другу дескриптором (часть интерфейса из копии).

Предел один на обе стороны: агент держит часть файлом и отдаёт её боту, бот отдаёт свою агенту; больше предела
не принимает ни та, ни другая сторона. Отказ сверх предела называет каждая сторона своим словом (`limit{why: size}`
у порта бота и у агента), поэтому чтение отвечает «не принято», а не отказом провода.
"""
from __future__ import annotations

import os
import tempfile
from typing import Final

from awgbot.proto.types import Fd

PART_MAX: Final = 64 * 1024 * 1024


def read_fd(fd: int, limit: int = PART_MAX) -> bytes | None:
    """Содержимое дескриптора вызывающего — своим дублем (чужой дескриптор не закрывается), с начала файла;
    больше `limit` — `None`."""
    with os.fdopen(os.dup(fd), "rb") as f:
        try:
            f.seek(0)
        except OSError:
            pass                                         # канал, а не файл: читаем с текущего места
        data = f.read(limit + 1)
    return None if len(data) > limit else data


def fd_of(data: bytes) -> Fd:
    """Дескриптор безымянного файла с содержимым, с начала: файла на диске нет, закрыл последний — пропал."""
    with tempfile.TemporaryFile() as tmp:
        tmp.write(data)
        tmp.flush()
        tmp.seek(0)
        return Fd(os.dup(tmp.fileno()))


__all__ = ["PART_MAX", "fd_of", "read_fd"]

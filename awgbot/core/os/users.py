"""users.py — учётные записи хоста: uid и gid пользователя по имени.

Хост с корнем `/` отвечает своей базой пользователей (`pwd`: те же источники, что у
`useradd` и systemd). У стенда и теста с подставным корнем базы пользователей своей нет —
учётные записи там только строки его `/etc/passwd`: служба хоста видит хост под корнем
так же, как его `/proc` и `/etc`, и пользователя, заведённого «на хосте» стенда, не путает с
пользователем машины, на которой стенд идёт.
"""
from __future__ import annotations

import pwd
from typing import Final

from awgbot.core.os import fileops
from awgbot.proto.errors import ApiError

PASSWD: Final = "/etc/passwd"
PASSWD_MAX: Final = 1 << 20             # байт файла учётных записей подставного корня


def ids(name: str, *, root: str = "/") -> tuple[int, int] | None:
    """uid и gid пользователя `name`; его нет (или файл учётных записей подставного корня не
    прочитан) — `None`."""
    if root == "/":
        try:
            got = pwd.getpwnam(name)
        except KeyError:
            return None
        return got.pw_uid, got.pw_gid
    try:
        text = fileops.read(fileops.under(root, PASSWD), PASSWD_MAX).decode("utf-8", "replace")
    except (OSError, ValueError, ApiError):
        return None
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) >= 4 and parts[0] == name and parts[2].isdigit() and parts[3].isdigit():
            return int(parts[2]), int(parts[3])
    return None


__all__ = ["PASSWD", "ids"]

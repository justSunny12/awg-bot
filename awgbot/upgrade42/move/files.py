"""files.py — файлы 5.0.0 в каталоге выхода.

Каталог выхода — новый и закрытый, на место его ставит шаг переключения; он же раздаёт владельцев: пользователей частей
до установки 5.0.0 на хосте нет. Оборванный выход не доделывают, а собирают заново, поэтому файл, который уже есть, — отказ.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Literal, NamedTuple

from ..errors import MoveError


class Out(NamedTuple):
    """Файл 5.0.0: путь на хосте, содержимое и чей он там."""
    path: str
    body: bytes
    owner: Literal["root", "agent"] = "root"
    mode: int = 0o600

    def __repr__(self) -> str:
        return f"Out({self.path})"                             # среди файлов — токен бота


def put(root: Path, outs: Iterable[Out]) -> None:
    """Разложить файлы под `root`; каталоги по пути — 0700, режим файла стоит до первого байта."""
    for out in outs:
        path = root / out.path.lstrip("/")
        try:
            for up in reversed(path.relative_to(root).parents):
                (root / up).mkdir(mode=0o700, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                os.fchmod(fd, out.mode)
                f.write(out.body)
                f.flush()
                os.fsync(fd)
        except FileExistsError:
            raise MoveError(out.path, "exists") from None
        except OSError as e:
            raise MoveError(out.path, "refused", type(e).__name__) from None

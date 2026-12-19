"""files.py — файлы установки 4.2.0 только чтением: от корня, по одному пути, без перехода по ссылкам.

Что прочитано, то и лежит по этому пути: ссылка на любом его отрезке — отказ, а не чтение чужого места (программа
работает от root, и прочитанное уезжает в файлы агента). Файла нет — `None`; пустой файл — пустая строка; всё прочее —
`SourceError`. Корень иной, чем `/`, — у тестов и у проверки на копии.
"""
from __future__ import annotations

import errno
import json
import os
import stat
from contextlib import suppress
from pathlib import Path
from typing import Final, Literal, NoReturn

from ..errors import SourceError

Kind = Literal["file", "dir", "link", "other"]
Json = dict[str, "Json"] | list["Json"] | str | int | float | bool | None
MAX: Final = 32 * 1024 * 1024                  # крупнейший разбираемый файл — списки доменов, единицы мегабайт
_DIR: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _refuse(path: str, code: str) -> NoReturn:
    raise SourceError(path, "unreadable", code) from None


def _kind(mode: int) -> Kind:
    return "link" if stat.S_ISLNK(mode) else "dir" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "other"


class Tree:
    """Файлы установки под корнем `root`; пути — абсолютные, как на хосте."""

    def __init__(self, root: Path = Path("/")) -> None:
        self._root = root

    def _open(self, path: str, flags: int) -> int | None:
        """Дескриптор пути, каждый отрезок — без перехода по ссылке; `None` — пути нет."""
        parts = path.split("/")[1:]
        if not path.startswith("/") or not all(p not in ("", ".", "..") for p in parts):
            raise ValueError(f"путь не абсолютный или не прямой: {path}")
        fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        for i, part in enumerate(parts):
            try:
                inner = os.open(part, flags if i == len(parts) - 1 else _DIR, dir_fd=fd)
            except FileNotFoundError:
                return None
            except OSError as e:
                _refuse(path, errno.errorcode.get(e.errno or 0, "OSError"))
            finally:
                os.close(fd)
            fd = inner
        return fd

    def raw(self, path: str) -> bytes | None:
        fd = self._open(path, _FILE)
        if fd is None:
            return None
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            _refuse(path, "not_file")
        with os.fdopen(fd, "rb") as f:
            try:
                body = f.read(MAX + 1)
            except OSError as e:
                _refuse(path, errno.errorcode.get(e.errno or 0, "OSError"))
        if len(body) > MAX:
            _refuse(path, "too_big")
        return body

    def text(self, path: str) -> str | None:
        body = self.raw(path)
        if body is None:
            return None
        with suppress(UnicodeDecodeError):
            return body.decode("utf-8")
        _refuse(path, "encoding")

    def json(self, path: str) -> Json:
        """Разобранный JSON. Файла нет — `None`, как и у записи `null`: ни один файл 4.2.0 её не хранит."""
        text = self.text(path)
        if text is None:
            return None
        with suppress(ValueError, RecursionError):
            found: Json = json.loads(text)
            return found
        _refuse(path, "json")

    def is_dir(self, path: str) -> bool:
        """Каталог ли это; нет пути — нет."""
        fd = self._open(path, _DIR)
        if fd is not None:
            os.close(fd)
        return fd is not None

    def names(self, path: str) -> dict[str, Kind] | None:
        """Что лежит в каталоге: имя → вид, по именам; `None` — каталога нет. Файл, который работающий бот убрал, пока
        каталог читали, — уже не лежит."""
        fd = self._open(path, _DIR)
        if fd is None:
            return None
        out: dict[str, Kind] = {}
        try:
            with os.scandir(fd) as found:
                for e in found:
                    with suppress(FileNotFoundError):
                        out[e.name] = _kind(e.stat(follow_symlinks=False).st_mode)
            return dict(sorted(out.items()))
        except OSError as e:
            _refuse(path, errno.errorcode.get(e.errno or 0, "OSError"))
        finally:
            os.close(fd)

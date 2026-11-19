"""zonehost.py — хост сборки службы хоста для гостевой зоны (`core/guest.py`).

Гостевой экземпляр исполняет те же модули службы хоста в своём процессе — не от root и в
пространстве своей зоны. Программы он запускает только исполнителем зоны (`ZoneRunner`:
закрытый перечень программ и их аргументов у агента), файлы — свои, от своего имени: те
же операции с файлами, что у хоста сервера.

Отказы запуска — той же формой, что у хоста сервера (`host.py`), чтобы модуль не знал,
в какой он сборке: программы нет в зоне или её нет в перечне исполнителя —
`unavailable{why: program}`; не уложилась в срок — `failed{why: timeout}`; код не из
принимаемых — `failed{why: exit}`.
"""
from __future__ import annotations

import logging
from typing import IO, Collection, Final, Mapping, Sequence

from awgbot.core.guest import ZoneRunner
from awgbot.core.os.fileops import READ_MAX, Space
from awgbot.core.os.host import Done, LinuxHost, errno_word, exit_failed
from awgbot.proto.errors import ApiError, clip

log = logging.getLogger("awgbot.core")


class ZoneHost:
    """Хост гостевой зоны: программы — исполнителем зоны, файлы — как у хоста сервера."""

    def __init__(self, runner: ZoneRunner) -> None:
        self._runner: Final = runner
        self._files: Final = LinuxHost()             # файлы — те же операции; программ у него нет

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        if not argv or any(type(arg) is not str or "\0" in arg for arg in argv):
            raise ValueError("команда — непустой список строк")
        if env:
            # исполнитель зоны окружения не принимает: модуль, которому оно нужно, в зоне не исполняется
            raise ValueError("программе в зоне окружение не передаётся")
        if not timeout > 0:
            raise ValueError("срок запуска — положительное число секунд")
        name = clip(argv[0].rsplit("/", 1)[-1])
        try:
            got = self._runner.run(list(argv), timeout=timeout, stdin=stdin)
        except PermissionError:
            log.warning("зона: программы %s нет в перечне исполнителя зоны", name)
            raise ApiError("unavailable", {"why": "program", "program": name}) from None
        except FileNotFoundError:
            raise ApiError("unavailable", {"why": "program", "program": name}) from None
        except TimeoutError:
            raise ApiError("failed", {"why": "timeout", "program": name}) from None
        except OSError as e:
            raise ApiError("failed", {"why": "spawn", "program": name, "detail": errno_word(e)}) from None
        done = Done(got.code, got.out.decode("utf-8", "replace"), got.err.decode("utf-8", "replace"))
        if done.code not in ok:
            raise exit_failed(name, done)
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        return self._files.read(path, limit=limit)

    def read_in(self, folder: str, name: str, *, limit: int = READ_MAX) -> bytes:
        return self._files.read_in(folder, name, limit=limit)

    def used_in(self, folder: str, name: str, *, ceil: int) -> int:
        return self._files.used_in(folder, name, ceil=ceil)

    def head_in(self, folder: str, name: str, n: int) -> bytes:
        return self._files.head_in(folder, name, n)

    def tail_in(self, folder: str, name: str, n: int) -> bytes:
        return self._files.tail_in(folder, name, n)

    def open_in(self, folder: str, name: str) -> int:
        return self._files.open_in(folder, name)

    def unlink_in(self, folder: str, name: str) -> bool:
        return self._files.unlink_in(folder, name)

    def mkdtemp(self, folder: str, prefix: str) -> str:
        return self._files.mkdtemp(folder, prefix)

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        self._files.write(path, data, mode=mode)

    def remove(self, path: str) -> bool:
        return self._files.remove(path)

    def exists(self, path: str) -> bool:
        return self._files.exists(path)

    def regular(self, path: str) -> bool:
        return self._files.regular(path)

    def names(self, path: str) -> tuple[str, ...]:
        return self._files.names(path)

    def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        self._files.mkdir(path, mode=mode)

    def chmod(self, path: str, mode: int) -> None:
        self._files.chmod(path, mode)

    def rmdir(self, path: str) -> bool:
        return self._files.rmdir(path)

    def mode(self, path: str) -> int | None:
        return self._files.mode(path)

    def link(self, path: str) -> str | None:
        return self._files.link(path)

    def owner(self, path: str) -> int | None:
        return self._files.owner(path)

    def space(self, path: str) -> Space | None:
        return self._files.space(path)

    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        return self._files.take(fd, path, limit=limit, mode=mode)

    def open(self, path: str) -> IO[bytes]:
        return self._files.open(path)

    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        return self._files.place(folder, name, source, mode=mode, owner=owner, limit=limit)

    def rename(self, folder: str, name: str, to: str) -> bool:
        return self._files.rename(folder, name, to)


__all__ = ["ZoneHost"]

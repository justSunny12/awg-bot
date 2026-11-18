"""host.py — хост глазами службы хоста: запуск программ и файлы.

Правила запуска:
- только перечисленные программы, скрипты поставки и названные помощники (`programs.py`), всегда
  списком аргументов — оболочки нет, строка от соседа командой стать не может; программа, которую
  `ip netns exec` запустит в пространстве, — тоже из перечня;
- окружение — своё: системный `PATH` и локаль `C` (вывод разбирается одинаково
  на любом хосте); что нужно программе сверх этого, называет вызывающий;
- срок называется при каждом запуске, умолчания нет; не уложилась — программа
  и её потомки сняты;
- ввод — только названный: без него программа читает пустоту, терминал и
  дескрипторы службы хоста к ней не попадают.

Отказы запуска — одной формой на всю службу хоста (`core/model.py`): программы на хосте
нет — `unavailable{why: program, program}`; не запустилась — `failed{why: spawn, program,
detail}`; не уложилась в срок — `failed{why: timeout, program, detail}`; код не из
принимаемых — `failed{why: exit, program, code, detail}`. `detail` — хвост вывода без
ключей одной строкой (`tail`) либо слово errno: текст ОС несёт пути, а путям в отказе
место только в `path`.

Отказы файлов модуль называет сам по своей операции (`read_failed`, `write_failed`):
`failed{why: read | write, path, detail}` — полный путь и слово errno.

Запись, закладка и копия из дескриптора — `fileops.py`; здесь хост их только отдаёт.
"""
from __future__ import annotations

import errno
import os
import re
import signal
import stat
import subprocess
from dataclasses import dataclass
from typing import IO, Collection, Final, Mapping, Protocol, Sequence

from awgbot.core.os import fileops
from awgbot.core.os.fileops import READ_MAX, Space, absolute, copy_fd, regular_size
from awgbot.core.os.programs import PATH_ENV, PROGRAMS, checked_env, program_of
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.types import SYS_TEXT_MAX, sys_text

TERM_GRACE_S: Final = 3.0                # между SIGTERM и SIGKILL снятой по сроку программе


@dataclass(frozen=True)
class Done:
    """Итог программы: код и вывод."""
    code: int
    out: str
    err: str


class Host(Protocol):
    """Хост: то, что модуль службы хоста вправе с ним делать."""

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        """Запустить программу. Код не из `ok` — `failed{why: exit}`; отказы — см. шапку."""
    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        """Файл целиком; нет файла — `FileNotFoundError`; длиннее `limit` — отказ `limit`."""
    def read_in(self, folder: str, name: str, *, limit: int = READ_MAX) -> bytes:
        """Файл `name` из каталога, где пишет чужой владелец: путь — как у `place`, файл — без
        следования ссылке и только обычный (иначе `OSError`); нет — `FileNotFoundError`."""
    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        """Записать файл подменой, с правами `mode`."""
    def remove(self, path: str) -> bool:
        """Удалить файл; `False` — его и не было."""
    def exists(self, path: str) -> bool: ...
    def regular(self, path: str) -> bool:
        """Обычный файл, сам, а не по ссылке (ссылка на файл — `False`); пути нет — `False`."""
    def names(self, path: str) -> tuple[str, ...]:
        """Имена в каталоге; каталога нет — пусто."""
    def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        """Каталог есть (один уровень: каталог над ним обязан быть). Уже есть — не трогается."""
    def chmod(self, path: str, mode: int) -> None:
        """Права файла или каталога — ровно `mode` (и у того, что уже было); пути нет — `FileNotFoundError`."""
    def rmdir(self, path: str) -> bool:
        """Удалить пустой каталог; `False` — его и не было; в нём что-то есть — `OSError`."""
    def mode(self, path: str) -> int | None:
        """Права файла (биты доступа) — чтобы подмена чужого конфига их сохранила; файла нет — `None`."""
    def link(self, path: str) -> str | None:
        """Куда ведёт символическая ссылка; её нет, это не ссылка или она не читается — `None`."""
    def owner(self, path: str) -> int | None:
        """uid владельца файла или каталога; пути нет или он не читается — `None`."""
    def space(self, path: str) -> Space | None:
        """Файловая система под путём (`statvfs`) и номер устройства пути; не открыть — `None`."""
    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        """Содержимое дескриптора соседа (обычный файл, с начала) — в новый файл
        `path` с правами `mode`; ответ — число байт. Не обычный файл — `invalid`;
        длиннее `limit` — `limit`, файла не остаётся; файл уже есть — `FileExistsError`.
        Дескриптор не закрывается: им владеет вызывающий."""
    def open(self, path: str) -> IO[bytes]:
        """Файл на чтение потоком — большое в память целиком не берётся; закрывает вызывающий."""
    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        """Закладка файла `name` в каталог `folder`, где пишет чужой владелец: ни каталог
        на пути, ни сам файл не могут оказаться ссылкой (ссылка на пути — `OSError`);
        владелец (`(uid, gid)`, `None` — свой) и права — у файла с первого байта.
        `source` — байты или дескриптор соседа (обычный файл, с начала); длиннее
        `limit` — отказ `limit`, на месте ничего не меняется. Ответ — число байт."""
    def rename(self, folder: str, name: str, to: str) -> bool:
        """Переименовать `name` в `to` внутри `folder`, открытого как у `place`; ссылка на месте имени
        переносится сама, её цель не трогается. `name` нет — `False`."""


# ── текст системы в отказе и исходе ──────────────────────────────────────────

def errno_word(e: OSError) -> str:
    """Ошибка ОС для данных отказа — словом errno (`ENOSPC`): текст ОС несёт путь,
    а путям в `detail` не место; слово сосед переводит человеку сам. Кода нет — `EIO`."""
    return errno.errorcode.get(e.errno or 0, "EIO")


_SECRET: Final = re.compile(r"[A-Za-z0-9+/]{42,44}=?")     # ключ WireGuard (base64 от 32 байт), в том числе без хвоста
# Ключ, обрезанный правкой руками, под `_SECRET` не подходит, а `awg` печатает его целиком. Короче
# 42 знаков по одной форме его не узнать (так же выглядят пути и слова) — узнаём по месту: значение,
# которое `awg` назвал негодным ключом, и всё, что стоит за именем ключа в напечатанной строке конфига
_KEY_SAID: Final = re.compile(r"(Key is not the correct length or format: `)[^'\n]*")
_KEY_LINE: Final = re.compile(r"((?:Private|Preshared)Key[ \t]*=[ \t]*)[A-Za-z0-9+/=]+", re.I)
_COLOR: Final = re.compile(r"\x1b\[[0-9;]*m")              # скрипты красят свои метки


def scrub(text: str) -> str:
    """Вывод программы — без ключей и без краски: строка, которую программа не разобрала и
    напечатала, может оказаться строкой конфига с ключом. Вычищать до обрезки
    хвоста: кусок ключа уже не узнать."""
    text = _KEY_SAID.sub(r"\1<key>", _COLOR.sub("", text))
    return _SECRET.sub("<key>", _KEY_LINE.sub(r"\1<key>", text))


def tail(text: str) -> str:
    """Хвост вывода программы для `detail` отказа и `Ran.text`: без ключей, последние
    строки одной строкой, не длиннее `SysText`."""
    return sys_text(scrub(text).strip()[-SYS_TEXT_MAX:])


def read_failed(path: str, e: OSError) -> ApiError:
    """Файл хоста есть, а не прочитан: `failed{why: read, path, detail}`."""
    return ApiError("failed", {"why": "read", "path": clip(path, 256), "detail": errno_word(e)})


def write_failed(path: str, e: OSError) -> ApiError:
    """Файл хоста не записан: `failed{why: write, path, detail}`."""
    return ApiError("failed", {"why": "write", "path": clip(path, 256), "detail": errno_word(e)})


def exit_failed(program: str, done: Done) -> ApiError:
    """Программа ответила кодом, который вызывающий не принял: `failed{why: exit}`."""
    return ApiError("failed", {"why": "exit", "program": clip(program), "code": done.code,
                               "detail": tail(done.err or done.out)})


class LinuxHost:
    """Настоящий хост."""

    def __init__(self, *, scripts: Sequence[str] = (), programs: Collection[str] = PROGRAMS,
                 helpers: Collection[str] = ()) -> None:
        """`scripts` — каталоги скриптов поставки (полные пути с косой чертой на
        конце): скрипт запускается только из них. `helpers` — помощники вне этих
        каталогов, каждый полным путём: запускается ровно названный файл, соседи
        по его каталогу — нет."""
        for folder in scripts:
            if not (folder.startswith("/") and folder.endswith("/")):
                raise ValueError(f"каталог скриптов {folder!r}: нужен полный путь с косой чертой на конце")
        for path in helpers:
            if type(path) is not str or path.endswith("/"):
                raise ValueError(f"помощник {path!r}: нужен полный путь файла")
            absolute(path)
        self._scripts: Final = tuple(scripts)
        self._programs: Final = frozenset(programs)
        self._helpers: Final = frozenset(helpers)

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        name = clip(program_of(argv, self._programs, self._scripts, self._helpers))
        if not timeout > 0:
            raise ValueError("срок запуска — положительное число секунд")
        full_env = {**checked_env(env), "PATH": PATH_ENV, "LANG": "C", "LC_ALL": "C"}
        try:
            proc = subprocess.Popen(list(argv), stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=full_env, cwd="/",
                                    close_fds=True, start_new_session=True)
        except FileNotFoundError:
            raise ApiError("unavailable", {"why": "program", "program": name}) from None
        except OSError as e:
            raise ApiError("failed", {"why": "spawn", "program": name, "detail": errno_word(e)}) from None
        try:
            out, err = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            out, err = _stop_group(proc)
            raise ApiError("failed", {"why": "timeout", "program": name,
                                      "detail": tail(_text(err) or _text(out))}) from None
        except BaseException:
            _kill_group(proc)
            proc.communicate()
            raise
        done = Done(proc.returncode, _text(out), _text(err))
        if done.code not in ok:
            raise exit_failed(name, done)
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        return fileops.read(path, limit)

    def read_in(self, folder: str, name: str, *, limit: int = READ_MAX) -> bytes:
        return fileops.read_in(folder, name, limit)

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        fileops.write(path, data, mode)

    def remove(self, path: str) -> bool:
        absolute(path)
        try:
            os.unlink(path)
        except FileNotFoundError:
            return False
        return True

    def exists(self, path: str) -> bool:
        absolute(path)
        return os.path.lexists(path)

    def regular(self, path: str) -> bool:
        absolute(path)
        try:
            return stat.S_ISREG(os.lstat(path).st_mode)
        except OSError:
            return False

    def names(self, path: str) -> tuple[str, ...]:
        absolute(path)
        try:
            return tuple(sorted(os.listdir(path)))
        except (FileNotFoundError, NotADirectoryError):
            return ()

    def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        fileops.mkdir(path, mode)

    def chmod(self, path: str, mode: int) -> None:
        absolute(path)
        os.chmod(path, mode)

    def rmdir(self, path: str) -> bool:
        absolute(path)
        try:
            os.rmdir(path)
        except FileNotFoundError:
            return False
        return True

    def mode(self, path: str) -> int | None:
        absolute(path)
        try:
            return stat.S_IMODE(os.stat(path).st_mode)
        except FileNotFoundError:
            return None

    def link(self, path: str) -> str | None:
        absolute(path)
        try:
            return os.readlink(path)
        except OSError:
            return None

    def owner(self, path: str) -> int | None:
        absolute(path)
        try:
            return os.stat(path).st_uid
        except OSError:
            return None

    def space(self, path: str) -> Space | None:
        return fileops.space(path)

    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        return fileops.take(fd, path, limit, mode)

    def open(self, path: str) -> IO[bytes]:
        absolute(path)
        return open(path, "rb")

    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        return fileops.place(folder, name, source, mode=mode, owner=owner, limit=limit)

    def rename(self, folder: str, name: str, to: str) -> bool:
        return fileops.rename_in(folder, name, to)


# ── запуск ───────────────────────────────────────────────────────────────────

def _text(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", "replace")


def _stop_group(proc: "subprocess.Popen[bytes]") -> tuple[bytes, bytes]:
    """Снять программу по сроку: сначала SIGTERM всей группе (скрипт успевает
    выйти сам и вернуть то, что держит ловушкой), через `TERM_GRACE_S` — SIGKILL."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        return proc.communicate(timeout=TERM_GRACE_S)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return proc.communicate()


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    """Снять программу вместе с потомками: она запущена в своей сессии."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


# Подставной хост тестов сверяет команды и дескрипторы теми же проверками, что настоящий
__all__ = ["Done", "Host", "LinuxHost", "READ_MAX", "Space", "absolute", "copy_fd", "regular_size", "program_of",
           "checked_env", "errno_word", "scrub", "tail", "read_failed", "write_failed", "exit_failed", "TERM_GRACE_S"]

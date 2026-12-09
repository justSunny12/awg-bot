"""host.py — хост глазами службы хоста: запуск программ и файлы.

Правила запуска:
- только перечисленные программы, скрипты поставки и названные помощники (`programs.py`), всегда
  списком аргументов — оболочки нет, строка от соседа командой стать не может; программа, которую
  `ip netns exec` запустит в пространстве, — тоже из перечня;
- окружение — своё: системный `PATH` и локаль `C` (вывод разбирается одинаково
  на любом хосте); что нужно программе сверх этого, называет вызывающий;
- программа ищется только в системных каталогах корня хоста (`root`: на хосте — `/`, у
  стенда и теста — подставной корень), скрипт — путём хоста под тем же корнем;
- срок называется при каждом запуске, умолчания нет (множитель сроков процесса его
  только укорачивает); не уложилась — программа и её потомки сняты;
- ввод — только названный: без него программа читает пустоту, терминал и
  дескрипторы службы хоста к ней не попадают.

Отказы запуска — одной формой на всю службу хоста (`core/model.py`): программы на хосте
нет — `unavailable{why: program, program}` (каталога скриптов поставки нет —
`unavailable{why: scripts}`); не запустилась — `failed{why: spawn, program,
detail}`; не уложилась в срок — `failed{why: timeout, program, detail}`; код не из
принимаемых — `failed{why: exit, program, code, detail}`; вывод одного потока больше
`OUT_MAX` — `failed{why: output, program, detail: EFBIG}`, программа снята сразу. `detail` — хвост вывода без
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
import select
import selectors
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from typing import IO, Collection, Final, Mapping, Protocol, Sequence

from awgbot.core.os import fileops
from awgbot.core.os.fileops import READ_MAX, Space, absolute, copy_fd, regular_size
from awgbot.core.os.programs import PATH_ENV, PROGRAMS, checked_env, program_of
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.types import SYS_TEXT_MAX, sys_text

TERM_GRACE_S: Final = 3.0                # между SIGTERM и SIGKILL снятой по сроку программе
# байт вывода программы в каждом потоке: с запасом над самым большим чтением (наборы транзита в
# сотни тысяч адресов), а программа, которая пишет без конца, памяти службы хоста не съест
OUT_MAX: Final = 64 << 20
_PIPE_CHUNK: Final = select.PIPE_BUF     # ввод программе — кусками, которые пишутся не блокируясь
_READ_CHUNK: Final = 64 * 1024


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
    def used_in(self, folder: str, name: str, *, ceil: int) -> int:
        """Место, которое занимает обычный файл `name` из каталога чужого владельца (блоки,
        не больше длины и `ceil`), без чтения файла; путь — как у `read_in`."""
    def head_in(self, folder: str, name: str, n: int) -> bytes:
        """Первые `n` байт обычного файла `name` из каталога чужого владельца; путь — как у `read_in`."""
    def tail_in(self, folder: str, name: str, n: int) -> bytes:
        """Последние `n` байт обычного файла `name` из каталога чужого владельца; путь — как у `read_in`."""
    def open_in(self, folder: str, name: str) -> int:
        """Обычный файл `name` из каталога чужого владельца — дескриптором на чтение (путь — как
        у `read_in`; канал на месте файла не держит открытие); закрывает вызывающий."""
    def unlink_in(self, folder: str, name: str) -> bool:
        """Убрать `name` из каталога чужого владельца (путь — как у `place`): ссылка убирается
        сама, её цель не трогается. `False` — его и не было."""
    def mkdtemp(self, folder: str, prefix: str) -> str:
        """Новый каталог `0700` со случайным именем в `folder`; ответ — его путь хоста."""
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


def exit_failed(program: str, done: Done, why: str = "exit") -> ApiError:
    """Программа ответила кодом, который вызывающий не принял: `failed{why, program, code, detail}` —
    `detail` хвостом вывода ошибок, а нет его — обычного вывода. `why` — шаг, на котором она
    отказала (`test`, `restart`, `check`…), без шага — `exit`."""
    return ApiError("failed", {"why": why, "program": clip(program), "code": done.code,
                               "detail": tail(done.err or done.out)})


def run_unit(host: Host, argv: Sequence[str], *, timeout: float) -> Done:
    """`systemctl stop | restart` над юнитом: код разбирает вызывающий. Снят по сроку —
    `timeout{why: unit, program: systemctl, seconds}`, а не `failed{why: timeout}`: задание
    systemd уже поставлено или идёт и может закончиться после ответа, исход не узнан.
    Откатывать ли поверх — решает вызывающий: `unit.restart` и адаптеры не откатывают (юнит
    ещё работает), записи резолвера и списки возвращают прежний файл и перезапускают ещё
    раз — без этого у всех не было бы DNS."""
    try:
        return host.run(argv, timeout=timeout, ok=range(256))
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == "timeout":
            raise ApiError("timeout", {"why": "unit", "program": "systemctl", "seconds": int(timeout)}) from None
        raise


class LinuxHost:
    """Настоящий хост."""

    def __init__(self, *, root: str = "/", scale: float = 1.0, scripts: Sequence[str] = (),
                 programs: Collection[str] = PROGRAMS, helpers: Collection[str] = ()) -> None:
        """`root` — корень хоста: под ним файлы, `/proc`, `/sys` и системные каталоги
        программ (`/` — сам хост; иной — подставной корень стенда или теста). Пути у
        методов — пути хоста, на диске они лежат под `root`. `scale` — множитель сроков
        программ (меньше 1 — только стенды и тесты). `scripts` — каталоги скриптов поставки
        (полные пути с косой чертой на конце): скрипт запускается только из них.
        `helpers` — помощники вне этих каталогов, каждый полным путём: запускается ровно
        названный файл, соседи по его каталогу — нет."""
        if root != "/" and (not root.startswith("/") or os.path.normpath(root) != root or "\0" in root):
            raise ValueError(f"корень хоста {root!r}: нужен полный путь")
        if not 0 < scale <= 1:
            raise ValueError("множитель сроков — больше 0 и не больше 1")
        for folder in scripts:
            if not (folder.startswith("/") and folder.endswith("/")):
                raise ValueError(f"каталог скриптов {folder!r}: нужен полный путь с косой чертой на конце")
        for path in helpers:
            if type(path) is not str or path.endswith("/"):
                raise ValueError(f"помощник {path!r}: нужен полный путь файла")
            absolute(path)
        self._root: Final = root
        self._scale: Final = scale
        self._scripts: Final = tuple(scripts)
        self._programs: Final = frozenset(programs)
        self._helpers: Final = frozenset(helpers)
        # системные каталоги программ — под корнем хоста; `PATH` процесса на поиск не влияет
        self._path_env: Final = PATH_ENV if root == "/" else ":".join(root + d for d in PATH_ENV.split(":"))

    def _real(self, path: str) -> str:
        return fileops.under(self._root, path)

    def _scripts_here(self, script: str) -> bool:
        """Каталог скриптов поставки, из которого назван скрипт, есть на хосте."""
        return any(os.path.isdir(self._real(folder.rstrip("/"))) for folder in self._scripts
                   if script.startswith(folder))

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        name = clip(program_of(argv, self._programs, self._scripts, self._helpers))
        if not timeout > 0:
            raise ValueError("срок запуска — положительное число секунд")
        full_env = {**checked_env(env), "PATH": self._path_env, "LANG": "C", "LC_ALL": "C"}
        # скрипт назван путём хоста — запускается файл под корнем; программа ищется по `PATH` своего окружения
        executable = self._real(argv[0]) if "/" in argv[0] else None
        try:
            proc = subprocess.Popen(list(argv), executable=executable,
                                    stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=full_env, cwd="/",
                                    close_fds=True, start_new_session=True)
        except FileNotFoundError:
            if executable is not None and argv[0] not in self._helpers and not self._scripts_here(argv[0]):
                raise ApiError("unavailable", {"why": "scripts"}) from None
            raise ApiError("unavailable", {"why": "program", "program": name}) from None
        except OSError as e:
            raise ApiError("failed", {"why": "spawn", "program": name, "detail": errno_word(e)}) from None
        got = _Output()
        try:
            _gather(proc, stdin, timeout * self._scale, got)
        except subprocess.TimeoutExpired:
            _stop_group(proc, TERM_GRACE_S * self._scale, got)
            raise ApiError("failed", {"why": "timeout", "program": name,
                                      "detail": tail(_text(bytes(got.err)) or _text(bytes(got.out)))}) from None
        except _TooMuch:
            # программа, выдавшая больше предела, памяти службы хоста не получает: снята сразу,
            # её вывод не разбирается
            _kill_group(proc)
            _reap(proc)
            raise ApiError("failed", {"why": "output", "program": name, "detail": "EFBIG"}) from None
        except BaseException:
            _kill_group(proc)
            _reap(proc)
            raise
        done = Done(proc.returncode, _text(bytes(got.out)), _text(bytes(got.err)))
        if done.code not in ok:
            raise exit_failed(name, done)
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        return fileops.read(self._real(path), limit)

    def read_in(self, folder: str, name: str, *, limit: int = READ_MAX) -> bytes:
        return fileops.read_in(folder, name, limit, root=self._root)

    def used_in(self, folder: str, name: str, *, ceil: int) -> int:
        return fileops.used_in(folder, name, ceil=ceil, root=self._root)

    def head_in(self, folder: str, name: str, n: int) -> bytes:
        return fileops.head_in(folder, name, n, root=self._root)

    def tail_in(self, folder: str, name: str, n: int) -> bytes:
        return fileops.tail_in(folder, name, n, root=self._root)

    def open_in(self, folder: str, name: str) -> int:
        return fileops.open_in(folder, name, root=self._root)

    def unlink_in(self, folder: str, name: str) -> bool:
        return fileops.unlink_in(folder, name, root=self._root)

    def mkdtemp(self, folder: str, prefix: str) -> str:
        real = fileops.mkdtemp(self._real(folder), prefix)
        return real if self._root == "/" else real[len(self._root):]

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        fileops.write(self._real(path), data, mode)

    def remove(self, path: str) -> bool:
        try:
            os.unlink(self._real(path))
        except FileNotFoundError:
            return False
        return True

    def exists(self, path: str) -> bool:
        return os.path.lexists(self._real(path))

    def regular(self, path: str) -> bool:
        try:
            return stat.S_ISREG(os.lstat(self._real(path)).st_mode)
        except OSError:
            return False

    def names(self, path: str) -> tuple[str, ...]:
        try:
            return tuple(sorted(os.listdir(self._real(path))))
        except (FileNotFoundError, NotADirectoryError):
            return ()

    def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        fileops.mkdir(self._real(path), mode)

    def chmod(self, path: str, mode: int) -> None:
        os.chmod(self._real(path), mode)

    def rmdir(self, path: str) -> bool:
        try:
            os.rmdir(self._real(path))
        except FileNotFoundError:
            return False
        return True

    def mode(self, path: str) -> int | None:
        try:
            return stat.S_IMODE(os.stat(self._real(path)).st_mode)
        except FileNotFoundError:
            return None

    def link(self, path: str) -> str | None:
        try:
            return os.readlink(self._real(path))
        except OSError:
            return None

    def owner(self, path: str) -> int | None:
        try:
            return os.stat(self._real(path)).st_uid
        except OSError:
            return None

    def space(self, path: str) -> Space | None:
        return fileops.space(self._real(path))

    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        return fileops.take(fd, self._real(path), limit, mode)

    def open(self, path: str) -> IO[bytes]:
        return open(self._real(path), "rb")

    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        return fileops.place(folder, name, source, mode=mode, owner=owner, limit=limit, root=self._root)

    def rename(self, folder: str, name: str, to: str) -> bool:
        return fileops.rename_in(folder, name, to, root=self._root)


# ── запуск ───────────────────────────────────────────────────────────────────

def _text(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", "replace")


class _TooMuch(Exception):
    """Вывод программы вырос за `OUT_MAX`."""


class _Output:
    """Вывод программы, прочитанный до сих пор (и после снятия по сроку — для хвоста отказа)."""

    def __init__(self) -> None:
        self.out = bytearray()
        self.err = bytearray()


def _gather(proc: "subprocess.Popen[bytes]", stdin: bytes | None, timeout: float, got: _Output) -> None:
    """Как `communicate`, но вывод каждого потока — не больше `OUT_MAX` (больше — `_TooMuch`,
    дочитывать не за чем): ввод пишется, вывод читается разом, пока программа не закроет оба
    потока и не выйдет. Не уложилась в `timeout` — `subprocess.TimeoutExpired`; прочитанное
    остаётся в `got`."""
    deadline = time.monotonic() + timeout
    pending = memoryview(stdin or b"")
    bufs: dict[int, bytearray] = {}
    with selectors.DefaultSelector() as sel:
        if proc.stdin is not None:
            if pending:
                sel.register(proc.stdin, selectors.EVENT_WRITE)
            else:
                proc.stdin.close()
        for stream, buf in ((proc.stdout, got.out), (proc.stderr, got.err)):
            if stream is not None and not stream.closed:
                sel.register(stream, selectors.EVENT_READ)
                bufs[stream.fileno()] = buf
        while sel.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            for key, _ in sel.select(left):
                if key.fileobj is proc.stdin:
                    try:
                        sent = os.write(key.fd, pending[:_PIPE_CHUNK])
                    except BrokenPipeError:
                        sent = len(pending)                  # программа ввода не читает — дописывать некому
                    pending = pending[sent:]
                    if not pending:
                        sel.unregister(key.fileobj)
                        _close(key.fileobj)
                    continue
                chunk = os.read(key.fd, _READ_CHUNK)
                if not chunk:
                    sel.unregister(key.fileobj)
                    _close(key.fileobj)
                    continue
                buf = bufs[key.fd]
                if len(buf) + len(chunk) > OUT_MAX:
                    raise _TooMuch()
                buf += chunk
    try:
        proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise subprocess.TimeoutExpired(proc.args, timeout) from None


def _close(stream: object) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except OSError:
            pass


def _reap(proc: "subprocess.Popen[bytes]") -> None:
    """Снятую программу — дождаться, не читая её вывод: свои концы потоков закрыты, и
    потомок, унёсший их с собой, вывод службе хоста больше не доставит."""
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        _close(stream)
    proc.wait()


def _stop_group(proc: "subprocess.Popen[bytes]", grace: float, got: _Output) -> None:
    """Снять программу по сроку: сначала SIGTERM всей группе (скрипт успевает
    выйти сам и вернуть то, что держит ловушкой), через `grace` (`TERM_GRACE_S` в
    масштабе сроков) — SIGKILL. Вывод, который она успеет дать, — в `got`, в том же
    пределе."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        _gather(proc, None, grace, got)
    except (subprocess.TimeoutExpired, _TooMuch):
        _kill_group(proc)
        _reap(proc)


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    """Снять программу вместе с потомками: она запущена в своей сессии."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


# Проверки путей, дескрипторов, программ и окружения (fileops, programs) — и под именем модуля службы хоста:
# тесты гоняют настоящую службу поверх подставного корня, своих проверок у подставного нет
__all__ = ["Done", "Host", "LinuxHost", "READ_MAX", "Space", "absolute", "copy_fd", "regular_size", "program_of",
           "checked_env", "errno_word", "scrub", "tail", "read_failed", "write_failed", "exit_failed",
           "run_unit", "TERM_GRACE_S"]

"""host.py — хост глазами core: запуск программ и файлы.

Правила запуска:
- только перечисленные программы, скрипты поставки и названные помощники (`programs.py`), всегда
  списком аргументов — оболочки нет, строка от соседа командой стать не может; программа, которую
  `ip netns exec` запустит в пространстве, — тоже из перечня;
- окружение — своё: системный `PATH` и локаль `C` (вывод разбирается одинаково
  на любом хосте); что нужно программе сверх этого, называет вызывающий;
- срок называется при каждом запуске, умолчания нет; не уложилась — программа
  и её потомки сняты, отказ `failed`;
- ввод — только названный: без него программа читает пустоту, терминал и
  дескрипторы core к ней не попадают;
- отказ программы — `failed` с её именем, кодом и хвостом вывода; программы на
  хосте нет — `unavailable`.

Файлы пишутся подменой: временный рядом, запись на диск, переименование —
наполовину записанного файла не бывает.

Двоичное от соседа приходит дескриптором (`take`): копия ложится новым файлом
(занятое имя и ссылка на его месте — отказ), только из обычного файла и не
длиннее названного предела.

В каталог, где пишет чужой владелец (хранилище и диск гостевого экземпляра),
файл кладётся только закладкой (`place`): путь не разбирается по имени, ссылка
на любом звене — отказ, владелец и права — у файла с первого байта; переименование там
(`rename`) — по тому же правилу.
"""
from __future__ import annotations

import errno
import os
import re
import secrets
import signal
import stat
import subprocess
from dataclasses import dataclass
from typing import IO, Callable, Collection, Final, Mapping, Protocol, Sequence

from awgbot.core.os.ipexec import netns_inner
from awgbot.core.os.programs import PATH_ENV, PROGRAMS
from awgbot.proto.errors import ApiError, clip

TAIL: Final = 2000                      # знаков хвоста вывода в отказе
READ_MAX: Final = 1 << 20               # байт файла хоста, читаемого целиком


@dataclass(frozen=True)
class Done:
    """Итог программы: код и вывод."""
    code: int
    out: str
    err: str


class Host(Protocol):
    """Хост: то, что модуль core вправе с ним делать."""

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        """Запустить программу. Код не из `ok` — отказ `failed`."""
    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        """Файл целиком; нет файла — `FileNotFoundError`; длиннее `limit` — отказ `limit`."""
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


def tail(text: str) -> str:
    """Хвост вывода программы для отказа: последние строки, не длиннее `TAIL`."""
    return clip(text.strip()[-TAIL:], TAIL)


def errno_word(e: OSError) -> str:
    """Ошибка ОС для данных отказа — словом errno (`ENOSPC`): текст ОС несёт путь,
    а путям в отказе не место; слово сосед переводит человеку сам. Кода нет — `EIO`."""
    return errno.errorcode.get(e.errno or 0, "EIO")


_SECRET: Final = re.compile(r"[A-Za-z0-9+/]{42,44}=?")     # ключ WireGuard (base64 от 32 байт), в том числе без хвоста
# Ключ, обрезанный правкой руками, под `_SECRET` не подходит, а `awg` печатает его целиком. Короче
# 42 знаков по одной форме его не узнать (так же выглядят пути и слова) — узнаём по месту: значение,
# которое `awg` назвал негодным ключом, и всё, что стоит за именем ключа в напечатанной строке конфига
_KEY_SAID: Final = re.compile(r"(Key is not the correct length or format: `)[^'\n]*")
_KEY_LINE: Final = re.compile(r"((?:Private|Preshared)Key[ \t]*=[ \t]*)[A-Za-z0-9+/=]+", re.I)


def scrub(text: str) -> str:
    """Вывод программы — без ключей: строка, которую программа не разобрала и
    напечатала, может оказаться строкой конфига с ключом. Вычищать до обрезки
    хвоста: кусок ключа уже не узнать."""
    text = _KEY_SAID.sub(r"\1<key>", text)
    return _SECRET.sub("<key>", _KEY_LINE.sub(r"\1<key>", text))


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
            raise ApiError("unavailable", {"cmd": name}) from None
        except OSError as e:
            raise ApiError("failed", {"cmd": name, "why": "spawn", "os": errno_word(e)}) from None
        try:
            out, err = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            out, err = _stop_group(proc)
            raise ApiError("failed", {"cmd": name, "why": "timeout", "tail": tail(_text(err) or _text(out))}) from None
        except BaseException:
            _kill_group(proc)
            proc.communicate()
            raise
        done = Done(proc.returncode, _text(out), _text(err))
        if done.code not in ok:
            raise ApiError("failed", {"cmd": name, "code": done.code, "tail": tail(done.err or done.out)})
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        absolute(path)
        with open(path, "rb") as src:
            data = src.read(limit + 1)
        if len(data) > limit:
            raise ApiError("limit", {"why": "file", "max": limit})
        return data

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        absolute(path)
        folder, base = os.path.split(path)
        staged = os.path.join(folder, f".{base}.{os.getpid()}.tmp")
        try:
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        except FileExistsError:
            # остаток процесса с тем же номером, убитого посреди записи (после перезагрузки номера
            # служб повторяются): свой же недописанный файл — убрать и начать заново. Своим он
            # считается, только если это обычный файл того же владельца; ссылка или чужой файл на
            # этом месте — отказ, как и прежде: root не убирает и не пишет то, что подложили
            left = os.lstat(staged)
            if not stat.S_ISREG(left.st_mode) or left.st_uid != os.geteuid():
                raise
            os.unlink(staged)
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        try:
            with os.fdopen(fd, "wb") as out:
                os.fchmod(out.fileno(), mode)                    # права — названные, umask не вмешивается
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(staged, path)
        except BaseException:
            try:
                os.unlink(staged)
            except OSError:
                pass
            raise
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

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
        absolute(path)
        try:
            os.mkdir(path, mode)
        except FileExistsError:
            if not os.path.isdir(path) or os.path.islink(path):
                raise                                    # на месте каталога — файл или ссылка: писать туда нельзя
            return
        # права — названные, umask не вмешивается; дескриптором созданного каталога: если его успели
        # подменить ссылкой, отказ, а не права цели ссылки
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fchmod(fd, mode)
        finally:
            os.close(fd)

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

    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        absolute(path)
        regular_size(fd, limit)
        # новый файл и только новый: имя в общем каталоге (/tmp) могли занять ссылкой
        out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        try:
            try:
                os.fchmod(out, mode)                             # права — названные, umask не вмешивается
                done = copy_fd(fd, lambda chunk: _write_all(out, chunk), limit)
                os.fsync(out)
            finally:
                os.close(out)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return done

    def open(self, path: str) -> IO[bytes]:
        absolute(path)
        return open(path, "rb")

    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        # Каталог чужого владельца может подменить любое звено под собой ссылкой — в любой
        # момент, и после проверки тоже. Поэтому путь не разбирается по имени ни разу: каталог
        # открывается от корня по звену без следования ссылкам, всё дальше — относительно его
        # дескриптора. Временный файл — новый (занятое имя или ссылка на нём — отказ), владелец и
        # права — дескриптором до данных; на место — переименованием в том же каталоге: ссылку на
        # месте `name` оно заменяет, а не проходит
        if not name or "/" in name or name in (".", "..") or "\0" in name:
            raise ValueError(f"имя файла {name!r}: одно звено пути")
        if isinstance(source, (bytes, bytearray)) and len(source) > limit:
            raise ApiError("limit", {"why": "file", "max": limit})
        if not isinstance(source, (bytes, bytearray)):
            regular_size(source, limit)
        dfd = open_dir_nofollow(folder)
        try:
            tmp = f".{name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
            try:
                try:
                    if owner is not None:
                        os.fchown(out, owner[0], owner[1])
                    os.fchmod(out, mode)                         # права — названные, umask не вмешивается
                    if isinstance(source, (bytes, bytearray)):
                        _write_all(out, bytes(source))
                        done = len(source)
                    else:
                        done = copy_fd(source, lambda chunk: _write_all(out, chunk), limit)
                    os.fsync(out)
                finally:
                    os.close(out)
                os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=dfd)
                except OSError:
                    pass
                raise
            os.fsync(dfd)
        finally:
            os.close(dfd)
        return done

    def rename(self, folder: str, name: str, to: str) -> bool:
        from awgbot.core.os.dirfd import rename_in     # он берёт отсюда открытие каталога без ссылок
        return rename_in(folder, name, to)


def open_dir_nofollow(folder: str) -> int:
    """Дескриптор каталога `folder`, открытого от корня по звену без следования
    ссылкам: звено-ссылка — `OSError` (ELOOP или ENOTDIR). Закрывает вызывающий."""
    absolute(folder)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in folder.strip("/").split("/"):
            if part:
                nxt = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def program_of(argv: Sequence[str], programs: Collection[str], scripts: Sequence[str],
               helpers: Collection[str] = ()) -> str:
    """Имя запускаемого — для журнала и отказа. Программа не из перечня или
    скрипт не из каталогов поставки и не из названных помощников (`helpers` —
    полные пути, сверка точная) — ошибка вызывающего кода (`ValueError`),
    до обращения к системе. Подставной хост в тестах проверяет тем же."""
    if not argv or any(type(arg) is not str or "\0" in arg for arg in argv):
        raise ValueError("команда — непустой список строк")
    head = argv[0]
    if "/" not in head:
        if head not in programs:
            raise ValueError(f"программы {head!r} нет в перечне core/os/programs.py")
        inner = netns_inner(argv) if head == "ip" else None
        if inner is not None:
            program_of(argv[inner:], programs, ())
        return head
    if os.path.normpath(head) != head or not (head in helpers or any(head.startswith(folder) for folder in scripts)):
        raise ValueError(f"скрипт {head!r} не из каталогов поставки")
    return os.path.basename(head)


COPY_CHUNK: Final = 1 << 20              # байт за одно чтение дескриптора


def regular_size(fd: int, limit: int) -> int:
    """Размер файла за дескриптором соседа. Не обычный файл (канал, сокет,
    устройство — чтение могло бы не кончиться) — `invalid`; больше `limit` —
    отказ `limit` до первого чтения."""
    try:
        st = os.fstat(fd)
    except OSError:
        raise ApiError("invalid", {"path": "$", "why": "fd"}) from None
    if not stat.S_ISREG(st.st_mode):
        raise ApiError("invalid", {"path": "$", "why": "fd_kind"})
    if st.st_size > limit:
        raise ApiError("limit", {"why": "file", "max": limit})
    return st.st_size


def copy_fd(fd: int, put: Callable[[bytes], None], limit: int) -> int:
    """Дескриптор с начала до конца — кусками в `put`; ответ — число байт. Читается
    по смещению (`pread`): позиция у дескриптора общая с соседом, и на неё не
    полагаемся. Файл вырос за `limit`, пока читался, — отказ `limit`."""
    done = 0
    while True:
        chunk = os.pread(fd, COPY_CHUNK, done)
        if not chunk:
            return done
        done += len(chunk)
        if done > limit:
            raise ApiError("limit", {"why": "file", "max": limit})
        put(chunk)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def absolute(path: str) -> None:
    """Путь файла хоста: полный, без «..» и повторов — иначе ошибка вызывающего кода."""
    if (not path.startswith("/") or path.startswith("//")        # «//» в начале normpath оставляет как есть
            or os.path.normpath(path) != path or "\0" in path):
        raise ValueError(f"путь {path!r}: нужен полный путь без «..» и повторов")


_ENV_NAME: Final = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_ENV_OWN: Final = frozenset({"PATH", "LANG", "LC_ALL"})


def checked_env(env: Mapping[str, str] | None) -> dict[str, str]:
    """Окружение, названное вызывающим, — сверх своего: где искать программы и
    как ей говорить, решает хост, а не вызывающий."""
    out = dict(env or {})
    for key, value in out.items():
        if type(key) is not str or _ENV_NAME.fullmatch(key) is None or key in _ENV_OWN:
            raise ValueError(f"переменная окружения {key!r}: имя не по форме или задаётся хостом")
        if type(value) is not str or "\0" in value:
            raise ValueError(f"переменная окружения {key}: значение — строка без NUL")
    return out


def _text(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", "replace")


TERM_GRACE_S: Final = 3.0                # между SIGTERM и SIGKILL снятой по сроку программе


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

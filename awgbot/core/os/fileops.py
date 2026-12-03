"""fileops.py — файлы хоста: запись подменой, копия из дескриптора соседа, закладка в
чужой каталог и переименование там, замеры файловой системы.

Файлы пишет процесс службы хоста от своего имени, программ здесь нет.

Файлы пишутся подменой: временный рядом, запись на диск, переименование — наполовину
записанного файла не бывает.

Двоичное от соседа приходит дескриптором (`take`): копия ложится новым файлом (занятое
имя и ссылка на его месте — отказ), только из обычного файла и не длиннее названного
предела.

В каталог, где пишет чужой владелец (каталог части
бота), файл кладётся только закладкой (`place`): путь не разбирается по имени, ссылка на
любом звене — отказ, владелец и права — у файла с первого байта; переименование там
(`rename_in`) — по тому же правилу.
"""
from __future__ import annotations

import errno
import fnmatch
import os
import re
import secrets
import stat
import tempfile
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.proto.errors import ApiError, invalid

READ_MAX: Final = 1 << 20               # байт файла хоста, читаемого целиком
COPY_CHUNK: Final = 1 << 20             # байт за одно чтение дескриптора
# временное имя записи подменой — `.<имя>.<pid>.<хвост>.tmp`: по нему и только по нему старт службы хоста
# узнаёт остаток записи, оборванной SIGKILL или питанием (`sweep_staged`); группа — имя записываемого файла
_STAGED: Final = re.compile(r"\.(.+)\.[0-9]+\.[0-9a-f]{8}\.tmp")


@dataclass(frozen=True)
class Space:
    """Файловая система под путём (как у `statvfs`): блоки, свободные, доступные не-root,
    размер блока; `dev` — номер устройства самого пути (`st_dev`)."""
    blocks: int
    free: int
    avail: int
    frsize: int
    dev: int


def absolute(path: str) -> None:
    """Путь файла хоста: полный, без «..» и повторов — иначе ошибка вызывающего кода."""
    if (not path.startswith("/") or path.startswith("//")        # «//» в начале normpath оставляет как есть
            or os.path.normpath(path) != path or "\0" in path):
        raise ValueError(f"путь {path!r}: нужен полный путь без «..» и повторов")


def read(path: str, limit: int = READ_MAX) -> bytes:
    absolute(path)
    with open(path, "rb") as src:
        data = src.read(limit + 1)
    if len(data) > limit:
        raise ApiError("limit", {"why": "file", "max": limit})
    return data


def under(root: str, path: str) -> str:
    """Настоящий путь файла хоста `path` при корне хоста `root` (`/` — сам хост; иной —
    подставной корень стенда или теста): путь проверяется как у `absolute`."""
    absolute(path)
    if root == "/":
        return path
    return root if path == "/" else root + path


def read_in(folder: str, name: str, limit: int = READ_MAX, *, root: str = "/") -> bytes:
    """Файл `name` из каталога `folder`, где пишет чужой владелец: каталог открыт как у
    `place`, сам файл — без следования ссылке и только обычный (ссылка — `OSError` ELOOP,
    не обычный файл — `OSError` EINVAL): root не прочтёт цель, подложенную ссылкой. Нет
    файла — `FileNotFoundError`; длиннее `limit` — отказ `limit`."""
    fd = _open_in(folder, name, root)
    try:
        buf = bytearray()
        copy_fd(fd, buf.extend, limit)
        return bytes(buf)
    finally:
        os.close(fd)


def open_in(folder: str, name: str, *, root: str = "/") -> int:
    """Обычный файл `name` в каталоге чужого владельца — дескриптором на чтение, без
    следования ссылкам на любом звене (как у `read_in`): то, что root прочтёт дальше, — тот
    самый файл, который проверен, а не то, что подложили на его имя после проверки.
    Открывается неблокирующим (канал на месте файла не держит поток). Закрывает вызывающий."""
    return _open_in(folder, name, root)


def tail_in(folder: str, name: str, n: int, *, root: str = "/") -> bytes:
    """Последние `n` байт обычного файла `name` в каталоге чужого владельца (короче — весь
    файл); путь — как у `read_in`."""
    fd = _open_in(folder, name, root)
    try:
        size = os.fstat(fd).st_size
        n = max(0, n)
        return os.pread(fd, n, max(0, size - n))
    finally:
        os.close(fd)


def _open_in(folder: str, name: str, root: str) -> int:
    """Обычный файл `name` в каталоге чужого владельца — дескриптором на чтение, без
    следования ссылкам на любом звене (как у `read_in`). Закрывает вызывающий."""
    _one(name)
    dfd = open_dir_nofollow(folder, root=root)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "не обычный файл")
    except BaseException:
        os.close(fd)
        raise
    return fd


def used_in(folder: str, name: str, *, ceil: int, root: str = "/") -> int:
    """Место, которое занимает обычный файл `name` в каталоге чужого владельца: блоки на
    диске, не больше длины и `ceil` — разреженный файл любой «длины» весит столько, сколько
    в нём записано, а сам файл в память не читается. Путь — как у `read_in`; нет —
    `FileNotFoundError`, ссылка или не обычный файл — `OSError`."""
    fd = _open_in(folder, name, root)
    try:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    return max(0, min(st.st_size, st.st_blocks * 512, ceil))


def head_in(folder: str, name: str, n: int, *, root: str = "/") -> bytes:
    """Первые `n` байт обычного файла `name` в каталоге чужого владельца (короче — весь
    файл); путь — как у `read_in`."""
    fd = _open_in(folder, name, root)
    try:
        return os.pread(fd, max(0, n), 0)
    finally:
        os.close(fd)


def write(path: str, data: bytes, mode: int = 0o600) -> None:
    absolute(path)
    folder, base = os.path.split(path)
    # временное имя — на запись, а не на процесс: две записи одного пути из разных потоков
    # иначе делили бы одно имя, и вторая убрала бы недописанный файл первой, а первая поставила
    # бы на место чужой недописанный. Занятое имя (ссылка или файл, подложенные заранее) — отказ
    staged = os.path.join(folder, staged_name(base))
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
    sync_dir(folder)


def staged_name(name: str) -> str:
    """Временное имя записи подменой файла `name` — на запись, а не на процесс (см. `write`)."""
    return f".{name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"


def sweep_staged(folder: str, *, scratch: bool = False,
                 names: tuple[str, ...] | None = None) -> tuple[int, int]:
    """Остатки оборванных записей в каталоге `folder` (настоящий путь) — прочь; ответ — сколько
    убрано и сколько осталось неснятыми (отказ `unlink`). Зовётся только на старте службы хоста,
    до открытия сокета: идущих записей ещё нет, и номер процесса в имени не сверяется — после
    перезагрузки он повторяется. Убираются только файлы и ссылки с именем временной записи
    (`scratch` — каталог одних копий на вызов: всё, кроме каталогов); `names` — общий каталог
    системы: только временные записи файлов с этими именами (шаблоны `fnmatch`), временный файл
    другой программы по тому же соглашению там не трогается. Рабочие и чужие файлы каталога не
    трогаются. Каталога нет или он не читается — (0, 0): уборка — не повод не подняться."""
    try:
        entries = os.listdir(folder)
    except OSError:
        return 0, 0
    done = left = 0
    for name in entries:
        if not scratch:
            found = _STAGED.fullmatch(name)
            if found is None or (names is not None
                                 and not any(fnmatch.fnmatchcase(found.group(1), own) for own in names)):
                continue
        path = os.path.join(folder, name)
        try:
            if stat.S_ISDIR(os.lstat(path).st_mode):
                continue
        except OSError:
            continue                                 # пропал между чтением каталога и проверкой — снимать нечего
        try:
            os.unlink(path)
        except FileNotFoundError:
            continue
        except OSError:
            left += 1
            continue
        done += 1
    if done:
        try:
            sync_dir(folder)
        except OSError:
            pass
    return done, left


def sync_dir(folder: str) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def mkdir(path: str, mode: int = 0o755) -> None:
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


def space(path: str) -> Space | None:
    """Файловая система под путём; путь не открывается — `None`."""
    absolute(path)
    try:
        st = os.statvfs(path)
        dev = os.stat(path).st_dev
    except OSError:
        return None
    return Space(st.f_blocks, st.f_bfree, st.f_bavail, st.f_frsize, dev)


def take(fd: int, path: str, limit: int, mode: int = 0o600) -> int:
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


def place(folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
          limit: int = READ_MAX, root: str = "/") -> int:
    # Каталог чужого владельца может подменить любое звено под собой ссылкой — в любой
    # момент, и после проверки тоже. Поэтому путь не разбирается по имени ни разу: каталог
    # открывается от корня по звену без следования ссылкам, всё дальше — относительно его
    # дескриптора. Временный файл — новый (занятое имя или ссылка на нём — отказ), владелец и
    # права — дескриптором до данных; на место — переименованием в том же каталоге: ссылку на
    # месте `name` оно заменяет, а не проходит
    _one(name)
    if isinstance(source, (bytes, bytearray)) and len(source) > limit:
        raise ApiError("limit", {"why": "file", "max": limit})
    if not isinstance(source, (bytes, bytearray)):
        regular_size(source, limit)
    dfd = open_dir_nofollow(folder, root=root)
    try:
        tmp = staged_name(name)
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


def rename_in(folder: str, name: str, to: str, *, root: str = "/") -> bool:
    """`name` → `to` в каталоге `folder`, открытом как у `place`; ссылка на месте имени
    переезжает как есть, её цель не открывается. `name` нет — `False`. Звено-ссылка на пути
    к каталогу — `OSError` (ELOOP или ENOTDIR), каталога нет — `FileNotFoundError`."""
    _one(name)
    _one(to)
    dfd = open_dir_nofollow(folder, root=root)
    try:
        try:
            os.rename(name, to, src_dir_fd=dfd, dst_dir_fd=dfd)
        except FileNotFoundError:
            return False
        os.fsync(dfd)
    finally:
        os.close(dfd)
    return True


def unlink_in(folder: str, name: str, *, root: str = "/") -> bool:
    """Убрать `name` из каталога `folder`, открытого как у `place`: ссылка на месте имени
    убирается сама, её цель не трогается. `name` нет — `False`."""
    _one(name)
    dfd = open_dir_nofollow(folder, root=root)
    try:
        try:
            os.unlink(name, dir_fd=dfd)
        except FileNotFoundError:
            return False
    finally:
        os.close(dfd)
    return True


def mkdtemp(folder: str, prefix: str) -> str:
    """Новый каталог `0700` со случайным именем внутри `folder` (настоящий путь): имя в общем
    каталоге (`/tmp`) не угадать заранее, а занять его ссылкой нельзя — каталог создаётся
    новым. Ответ — настоящий путь."""
    absolute(folder)
    return tempfile.mkdtemp(prefix=prefix, dir=folder)


def open_dir_nofollow(folder: str, *, root: str = "/") -> int:
    """Дескриптор каталога `folder`, открытого от корня хоста `root` по звену без
    следования ссылкам: звено-ссылка — `OSError` (ELOOP или ENOTDIR). Путь до самого
    корня хоста не разбирается: он задан процессу, а не тем, кто пишет в каталог.
    Закрывает вызывающий."""
    absolute(folder)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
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


def regular_size(fd: int, limit: int) -> int:
    """Размер файла за дескриптором соседа. Дескриптор не открыт — `invalid{why: absent}`;
    не обычный файл (канал, сокет, устройство — чтение могло бы не кончиться) —
    `invalid{why: fd_kind}`; больше `limit` — отказ `limit` до первого чтения."""
    try:
        st = os.fstat(fd)
    except OSError:
        raise invalid("$", "absent") from None
    if not stat.S_ISREG(st.st_mode):
        raise invalid("$", "fd_kind")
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


def _one(name: str) -> None:
    if not name or "/" in name or name in (".", "..") or "\0" in name:
        raise ValueError(f"имя файла {name!r}: одно звено пути")

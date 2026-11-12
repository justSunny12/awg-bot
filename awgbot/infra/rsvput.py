"""
rsvput.py — файл гостевому экземпляру при живом госте: снимок реплики `rep.bin`,
пул адресов Telegram `tg_pool.json`, отметка `tg_take`.

Хранилище и диск гостя принадлежат его пользователю: по имени пути в них root
пишет туда, куда покажет подложенная ссылка. Поэтому бот резерва и процесс
открытия сами туда не пишут — файл кладёт служба хоста (`zone.guest_put`)
закладкой: каталог, предел и права называет она, путь не разбирается по имени.
Содержимое уходит дескриптором безымянного временного файла этого процесса.
Имена — `rsvzone.guest_put`.

Читает бот резерва оттуда только данные (снимок реплики под K, порт вебхука) и
только так, чтобы подложенное не заставило его прочесть чужой файл или
повиснуть: последнее звено — без следования ссылке, только обычный файл и не
больше предела (канал или устройство на месте файла — отказ, а не ожидание
писателя). Имена — `rsvzone.guest_read`, `rsvzone.guest_json`, `rsvzone.rep_sizes`.
"""
from __future__ import annotations

import errno
import json
import os
import stat
import tempfile

from awgbot.common import config


def put(name: str, data: bytes | str) -> None:
    """Положить гостю файл `name` (`rep.bin`, `tg_pool.json`, `tg_take`). Отказ
    службы хоста — `OSError` со словами отказа: вызывающие ловят его, как ловили
    отказ записи файла."""
    from awgbot.infra import coreclient, rsvzone
    from awgbot.proto.types import Fd
    if config.GUEST:
        raise OSError(rsvzone.GUEST_REFUSED)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    with tempfile.TemporaryFile() as f:
        f.write(raw)
        f.flush()
        try:
            rsvzone._call("файл гостю", lambda: coreclient.zone().guest_put(name, Fd(f.fileno())))   # type: ignore[arg-type]
        except rsvzone.ZoneError as e:
            raise OSError(str(e)) from None


def _open(path) -> tuple[int, int]:
    """(дескриптор, размер) обычного файла `path`; ссылка на месте файла, канал,
    устройство — `OSError`. Закрывает вызывающий."""
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "не обычный файл", str(path))
    except BaseException:
        os.close(fd)
        raise
    return fd, st.st_size


CHUNK = 1024 * 1024               # чтение кусками: буфер под весь предел (гигабайты) система могла не дать
_read = os.read                   # чтение куска — имя модуля: тест считает, сколько просили


def read(path, limit: int) -> bytes:
    """Файл каталога гостя целиком; больше `limit` — `OSError` (EFBIG). Читается кусками до
    `min(размер, limit)` и байта за ним (буфер под весь предел не просится); файл вырос после
    проверки размера — дальше, тоже кусками, но не дальше предела и байта за ним. Память всё же
    кончилась — тот же отказ чтения (`OSError`, ENOMEM)."""
    fd, size = _open(path)
    try:
        if size > limit:
            raise OSError(errno.EFBIG, "больше предела", str(path))
        want = min(size, limit) + 1
        parts: list[bytes] = []
        got = 0
        while got <= limit:
            ahead = want - got if got < want else CHUNK
            piece = _read(fd, min(CHUNK, ahead, limit + 1 - got))
            if not piece:
                break
            parts.append(piece)
            got += len(piece)
        data = b"".join(parts)
    except MemoryError:
        raise OSError(errno.ENOMEM, "не хватило памяти на чтение", str(path)) from None
    finally:
        os.close(fd)
    if len(data) > limit:
        raise OSError(errno.EFBIG, "больше предела", str(path))
    return data


def head(path, n: int) -> tuple[bytes, int]:
    """Первые `n` байт файла каталога гостя и его размер."""
    fd, size = _open(path)
    try:
        return os.pread(fd, n, 0), size
    finally:
        os.close(fd)


def used(base, *parts: str, ceil: int) -> int:
    """Сколько места на деле занимает обычный файл `base/parts…` каталога гостя — для
    потолков памяти, которые root ставит юнитам: каталог `base` и каждое звено ниже —
    без следования ссылкам, только обычный файл, занятое место (`st_blocks`: разреженный
    файл любого «размера» весит столько, сколько записано), не больше `ceil`. У честного
    файла это его размер. Нет, ссылка, не обычный — `OSError`."""
    dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(str(base), dflags)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, dflags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        f = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        st = os.fstat(f)
    finally:
        os.close(f)
    if not stat.S_ISREG(st.st_mode):
        raise OSError(errno.EINVAL, "не обычный файл", str(parts[-1]))
    return max(0, min(int(st.st_size), int(st.st_blocks) * 512, int(ceil)))


def read_json(path, limit: int = 64 * 1024) -> dict:
    """JSON-объект из каталога гостя; нет, не читается, не объект — пусто (как `jsonfile.read_dict`)."""
    try:
        got = json.loads(read(path, limit).decode("utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}

"""fds.py — права подключившегося и файловые дескрипторы при сообщении.

Двоичное больше 64 КиБ и открытые сокеты ходят между частями дескриптором
(`SCM_RIGHTS`), а не телом сообщения. Получатель владеет полученным
экземпляром и закрывает его сам. У отправителя: дескриптор-аргумент остаётся
за вызывающим (он закрывает свой экземпляр, когда сочтёт нужным);
дескриптор-ответ метод отдаёт насовсем — транспорт исполнителя закрывает его
экземпляр после отправки.
"""
from __future__ import annotations

import os
import socket
import struct
import sys
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Cred:
    """Кто на том конце локального сокета — со слов ядра, не клиента."""
    uid: int
    gid: int
    pid: int = 0                         # процесс на том конце; 0 — ядро не назвало


def peer_cred(sock: socket.socket) -> Cred | None:
    """Пользователь и группа подключившегося процесса; не узнать — `None`
    (такому соединению класс клиента не выдаётся)."""
    try:
        if sys.platform.startswith("linux"):
            # uid_t и gid_t беззнаковые: (uid_t)-1 знаковым разбором стал бы -1 и совпал бы с числом «нет такого»
            raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3I"))
            pid, uid, gid = struct.unpack("3I", raw)
            return Cred(uid, gid, pid)
        if sys.platform == "darwin":                       # тестовая зона: LOCAL_PEERCRED, struct xucred
            raw = sock.getsockopt(0, 0x001, 76)
            _version, uid, ngroups = struct.unpack_from("IIh", raw, 0)
            gid = struct.unpack_from("I", raw, 12)[0] if ngroups > 0 else os.getgid()
            return Cred(uid, gid)
    except OSError:
        return None
    return None


def close_all(fds: Iterable[int]) -> None:
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def dup_all(fds: Iterable[int]) -> list[int]:
    """Копии дескрипторов — для вызова в процессе: у получателя свои, как после сокета."""
    out: list[int] = []
    try:
        for fd in fds:
            out.append(os.dup(fd))
    except OSError:
        close_all(out)
        raise
    return out


def is_open(value: object) -> bool:
    """Открытый файловый дескриптор: целое и ядро его знает."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return False
    try:
        os.fstat(value)
    except OSError:
        return False
    return True

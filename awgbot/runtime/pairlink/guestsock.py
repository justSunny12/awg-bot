"""
guestsock.py — кто вправе на локальном канале гостя (`guestctl.py`).

Гостевой экземпляр работает не от root, а бот резерва — от root. Сокет канала
лежит в каталоге состояния зоны (гость туда не пишет), владелец — root, группа —
пользователя гостевого экземпляра, права 0660: подключиться к unix-сокету можно
только с правом записи на него. Слушатель принимает соединение только от
пользователя гостя — со слов ядра (`SO_PEERCRED`), а не клиента; чужому — отказ
и строка в журнал. Гость подключается, только если файл сокета принадлежит root
(`rsvzone.GUEST_SOCK_OWNER`): сокет, положенный не ботом резерва, — не его канал.
"""
from __future__ import annotations

import asyncio
import logging
import os

from awgbot.proto.transport.fds import peer_cred

log = logging.getLogger(__name__)


def grant(path: str) -> bool:
    """Сокет `path` — группе пользователя гостя (0660, владелец прежний). Пользователя
    ещё нет (зону ни разу не поднимали) или не вышло — False: сокет остаётся 0600,
    вызывающий повторит позже."""
    from awgbot.infra import rsvzone
    ids = rsvzone.guest_ids()
    if ids is None:
        return False
    try:
        os.chown(path, -1, ids[1])
        os.chmod(path, 0o660)
    except OSError as e:
        log.warning("локальный канал гостя: сокет не открыт группе гостевого экземпляра: %s", e)
        return False
    return True


def peer_is_guest(writer: asyncio.StreamWriter) -> bool:
    """Подключился пользователь гостевого экземпляра — со слов ядра; иначе строка в журнал."""
    from awgbot.infra import rsvzone
    sock = writer.get_extra_info("socket")
    cred = peer_cred(sock) if sock is not None else None
    ids = rsvzone.guest_ids()
    if cred is not None and ids is not None and cred.uid == ids[0]:
        return True
    log.warning("локальный канал гостя: подключение не от пользователя гостевого экземпляра (uid %s) — отказ",
                cred.uid if cred is not None else "не узнать")
    return False


def sock_ours(path: str) -> bool:
    """Файл сокета принадлежит root (`GUEST_SOCK_OWNER`) — канал бота резерва."""
    from awgbot.infra import rsvzone
    try:
        return os.lstat(path).st_uid == rsvzone.GUEST_SOCK_OWNER
    except OSError:
        return False

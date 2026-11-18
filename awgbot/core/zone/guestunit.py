"""guestunit.py — юнит гостевого экземпляра и файлы ему.

Гостевой экземпляр работает от своего пользователя (`GUEST_USER`), и его хранилище и диск —
его каталоги: служба хоста пишет туда только закладкой (`Host.place` — ссылка на пути не
проходит), сразу с владельцем-гостем.

Простой гостя — только `inactive` и `failed`: «запускается» (ждёт перезапуска),
«останавливается» (процесс гостя ещё жив) и молчание systemd — не простой. Под живым гостем
хранилище не монтируется заново и каталоги ему не раздаются: он подменял бы звенья путей,
пока в них пишут.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.core.os import users
from awgbot.core.os.host import Host, tail, write_failed
from awgbot.core.zone._res import GUEST_UNIT, GUEST_USER, RUN_DIR, VAR_DIR
from awgbot.core.zone.model import DB_SIZE_CEIL, GuestFile
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.core")

SHOW_S: Final = 4.0                       # состояние юнита: класс «чтение»
RESET_S: Final = 30.0
UNIT_S: Final = 60.0                      # запуск и остановка: остановка гостя ждёт его TimeoutStopSec
_IDLE: Final = frozenset({"inactive", "failed"})
# файлы гостю при живом госте: имя → (каталог, предел байт, права); других имён нет
GUEST_FILES: Final[dict[str, tuple[str, int, int]]] = {
    "rep.bin": (VAR_DIR, DB_SIZE_CEIL, 0o600),       # снимок реплики под K — на диск гостя
    "tg_pool.json": (RUN_DIR, 64 * 1024, 0o644),     # пул адресов Telegram: секретов в нём нет
    "tg_take": (RUN_DIR, 64, 0o600),                 # отметка «ставь вебхук»
}


def guest_ids(root: str = "/") -> tuple[int, int]:
    """uid и gid пользователя гостевого экземпляра на хосте с корнем `root`; его нет —
    `failed{why: user}`."""
    got = users.ids(GUEST_USER, root=root)
    if got is None:
        raise ApiError("failed", {"why": "user"})
    return got


class GuestUnit:
    def __init__(self, host: Host, *, ids: Callable[[], tuple[int, int]]) -> None:
        self._host: Final = host
        self.ids: Final = ids

    def active(self) -> bool:
        try:
            return self._host.run(["systemctl", "is-active", "--quiet", GUEST_UNIT], timeout=SHOW_S,
                                  ok=range(256)).code == 0
        except ApiError:
            return False

    def idle(self) -> None:
        """Гость не работает — иначе `busy{why: guest}`, ничего не тронуто. Работает или
        systemd о нём не ответил — одно и то же."""
        try:
            got = self._host.run(["systemctl", "is-active", GUEST_UNIT], timeout=SHOW_S, ok=range(256))
            idle = got.out.strip() in _IDLE
        except ApiError:
            idle = False
        if not idle:
            raise ApiError("busy", {"why": "guest"})

    def start(self) -> None:
        self._host.run(["systemctl", "reset-failed", GUEST_UNIT], timeout=RESET_S, ok=range(256))
        done = self._host.run(["systemctl", "start", GUEST_UNIT], timeout=UNIT_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"why": "start", "program": "systemctl", "code": done.code,
                                      "detail": tail(done.err or done.out)})

    def stop(self) -> None:
        done = self._host.run(["systemctl", "stop", GUEST_UNIT], timeout=UNIT_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"why": "stop", "program": "systemctl", "code": done.code,
                                      "detail": tail(done.err or done.out)})

    def put(self, name: GuestFile, data: Fd) -> None:
        try:                                             # дескриптор — свой экземпляр: закрыть при любом исходе
            spec = GUEST_FILES.get(name)
            if spec is None:
                raise invalid("name", "enum")
            folder, limit, mode = spec
            ids = self.ids()
            try:
                self._host.place(folder, name, data, mode=mode, owner=ids, limit=limit)
            except OSError as e:
                raise write_failed(f"{folder}/{name}", e) from None
        finally:
            close_all((data,))
        log.info("гостю положен %s", name)

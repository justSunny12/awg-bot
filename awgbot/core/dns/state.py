"""state.py — резолверы хоста со слов хоста: стоит ли конфиг, что в нём, активна ли служба.

Конфиги ведут скрипты поставки (`setup.py`); здесь — только чтение. Служба «активна» —
`ActiveState` systemd `active` или `reloading`; systemd не ответил или промолчал —
`None`: «не узнать» — не «лежит», по нему никто не тревожит и адрес не снимает.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.core.dns import bind
from awgbot.core.dns._res import ADMIN_CONF, ADMIN_UNIT, INTERCEPT_CONF, USERS_CONF
from awgbot.core.dns.model import LISTEN, AdminDns, DnsBind, UsersDns
from awgbot.core.os.host import Host, read_failed
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4

log = logging.getLogger("awgbot.core")

SHOW_S: Final = timeouts.LOCAL_READ - 1.0
READ_MAX: Final = 1 << 20
_ALIVE: Final = frozenset({"active", "reloading"})


def listen_of(text: str | None) -> tuple[Addr4, ...]:
    """Адреса строк `listen-address=` файла экземпляра — IPv4 по форме, без повторов, не больше `LISTEN`."""
    listen: list[Addr4] = []
    for line in (text or "").splitlines():
        if not line.startswith("listen-address="):
            continue
        for value in line.split("=", 1)[1].split(","):
            addr = value.strip()
            if SHAPES[Addr4](addr) and addr not in listen and len(listen) < LISTEN:
                listen.append(Addr4(addr))
    return tuple(listen)


class Resolvers:
    def __init__(self, host: Host, *, users_unit: str, clock: Callable[[], float] = time.monotonic) -> None:
        """`users_unit` — служба резолвера пользователей (окружение юнита службы хоста); `clock` — монотонные часы
        хоста для срока, сколько юнит запущен."""
        self._host: Final = host
        self._users_unit: Final = users_unit
        self._clock: Final = clock

    def users(self) -> UsersDns:
        text = self._conf(USERS_CONF)
        return UsersDns(text is not None, listen_of(text), self._active(self._users_unit))

    def bind(self) -> DnsBind:
        """Адреса экземпляра — по обоим его файлам: перехват слушает тот же процесс, что и резолвер пользователей,
        и мёртв вместе с ним, даже когда резолвера пользователей нет вовсе."""
        users = listen_of(self._conf(USERS_CONF))
        intercept = listen_of(self._conf(INTERCEPT_CONF))
        if not users and not intercept:                     # судить нечего — и программы звать незачем
            return DnsBind(active=None, users=(), intercept=(), own=(), holders=(), host_dns=False, up_s=None)
        return bind.resolver_bind(self._host, self._users_unit, users=users, intercept=intercept, clock=self._clock)

    def admin(self) -> AdminDns:
        text = self._conf(ADMIN_CONF)
        upstream: Addr4 | None = None
        for line in (text or "").splitlines():
            if line.startswith("server="):
                value = line.split("=", 1)[1].strip()
                upstream = Addr4(value) if SHAPES[Addr4](value) else None
                break
        return AdminDns(text is not None, upstream, self._active(ADMIN_UNIT))

    def _conf(self, path: str) -> str | None:
        """Конфиг как записан; нет — `None`; есть, а не прочитан — `failed{why: read}`."""
        try:
            return self._host.read(path, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(path, e) from None
        except ApiError:                                    # длиннее предела — не конфиг резолвера
            raise ApiError("failed", {"why": "read", "path": path}) from None

    def _active(self, unit: str) -> bool | None:
        name = unit if unit.endswith(".service") else f"{unit}.service"
        try:
            done = self._host.run(["systemctl", "show", name, "--property=ActiveState"], timeout=SHOW_S, ok=range(256))
        except ApiError as e:
            log.debug("юнит %s: состояние не прочитано (%s %s)", name, e.name, e.data.get("why") or "")
            return None
        state = dict(ln.split("=", 1) for ln in done.out.splitlines() if "=" in ln).get("ActiveState", "")
        if done.code != 0 or not state:
            return None
        return state in _ALIVE

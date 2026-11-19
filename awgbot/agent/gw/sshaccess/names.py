"""names.py — сеть модуля gw.sshaccess: разрешение имён списка входа и хоста сервера из процесса агента.

`Names.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом или не уложился
в `model.RESOLVE_S` — `OSError` (в том числе `TimeoutError`). Имя, которое резолвер не принимает вовсе (метка длиннее
63 знаков или пустая — отказ кодека имён `UnicodeError`), — тоже `OSError`: такое имя «не разрешилось», как любое
другое, а не исключение мимо обработчиков, срывающее замер монитора. Исполнение — `Dns`: у `getaddrinfo` своего срока нет
(системный — по 5 с на каждый сервер `resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный
бросается. Поток — свой у каждого запроса, а не из пула: зависшие запросы прежних имён занимали бы пул, и следующее
имя теряло бы свой срок в очереди, так и не спросив резолвер. Брошенный поток отвисает сам (системный срок), новых
запросов он не держит.

`Remembered` — память ответов на `TTL`: такт монитора, экран и правка списка спрашивают одно и то же, а резолвер
спрашивать на каждое чтение незачем. DNS не ответил — прежний ответ, пусть и просроченный: моргнувший резолвер не
должен запереть администратора снаружи; прежнего нет — пусто (имя «не разрешается», держатся адреса, записанные в
`firewall.env` прошлым удачным разрешением). Неответ не запоминается. Часы — монотонные часы сборки.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Callable, Final, Protocol, Sequence

from awgbot.agent.gw.sshaccess.model import RESOLVE_S

TTL: Final = 15 * 60                     # с — сколько ответ годен без нового запроса

Lookup = Callable[[str], Sequence[tuple[Any, ...]]]     # ответ в форме `socket.getaddrinfo`: адрес — `[4][0]`


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


def _system(name: str) -> Sequence[tuple[Any, ...]]:
    return socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)


class Dns:
    """`lookup` — системный резолвер (`socket.getaddrinfo`); тестам — свой."""

    def __init__(self, *, timeout: float = RESOLVE_S, lookup: Lookup = _system) -> None:
        self._timeout: Final = float(timeout)
        self._lookup: Final = lookup

    def resolve(self, name: str) -> list[str]:
        box: dict[str, Any] = {}
        done = threading.Event()

        def ask() -> None:
            try:
                box["out"] = self._lookup(name)
            except BaseException as e:            # noqa: BLE001 — отказ резолвера отдаётся спросившему как есть
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=ask, name="awg-gw-names", daemon=True).start()
        if not done.wait(self._timeout):
            raise TimeoutError(name)
        error = box.get("error")
        if isinstance(error, UnicodeError):
            raise OSError(f"имя не принято резолвером: {type(error).__name__}") from error
        if error is not None:
            raise error
        return sorted({str(i[4][0]).split("%")[0] for i in box["out"]})


class Remembered:
    def __init__(self, names: Names, *, monotonic: Callable[[], float], ttl: float = TTL) -> None:
        self._names: Final = names
        self._monotonic: Final = monotonic
        self._ttl: Final = float(ttl)
        self._lock: Final = threading.Lock()
        self._memo: dict[str, tuple[float, list[str]]] = {}

    def resolve(self, name: str) -> list[str]:
        now = self._monotonic()
        with self._lock:
            hit = self._memo.get(name)
        if hit is not None and hit[0] > now:
            return list(hit[1])
        try:
            got = sorted({str(a).split("%")[0] for a in self._names.resolve(name)})
        except (OSError, UnicodeError):                   # не разрешилось (в том числе имя не по форме кодека)
            return list(hit[1]) if hit is not None else []
        with self._lock:
            self._memo[name] = (now + self._ttl, got)
        return list(got)


__all__ = ["Dns", "Names", "Remembered", "TTL"]

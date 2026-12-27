"""names.py — имя в адреса со сроком и память ответов: одно правило для всех, кто спрашивает резолвер системы.

`lookup` — запрос не дольше срока: у `getaddrinfo` своего нет (по 5 с на каждый сервер `resolv.conf`), поэтому он идёт
в своём потоке-демоне (`deadline.bounded`), а просроченный бросается. Поток — свой у каждого запроса, а не из пула:
зависшие запросы прежних имён занимали бы пул, и следующее имя теряло бы свой срок в очереди, так и не спросив
резолвер. Имя, которое резолвер не принимает вовсе (метка пустая или длиннее 63 знаков — отказ кодека имён
`UnicodeError`), — тоже `OSError`: такое имя «не разрешилось», как любое другое, а не исключение мимо обработчиков.

`Remembered` — память ответов на `TTL`: такт, экран и правка списка спрашивают одно и то же, а резолвер спрашивать на
каждое чтение незачем. DNS не ответил — прежний ответ, пусть и просроченный: моргнувший резолвер не должен запереть
администратора снаружи; прежнего нет — пусто (имя «не разрешается», что держать взамен, решает спросивший). Неответ
не запоминается: следующий вызов спросит снова. Часы — монотонные часы сборки.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Callable, Final, Iterable, Protocol, Sequence

from awgbot.common.deadline import Late, bounded

TTL: Final = 15 * 60                     # с — сколько ответ годен без нового запроса

Ask = Callable[[str], Sequence[tuple[Any, ...]]]     # ответ в форме `socket.getaddrinfo`: адрес — `[4][0]`


class Names(Protocol):
    """Порт сети модуля, которому нужны адреса имени."""

    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


def ask_any(name: str) -> Sequence[tuple[Any, ...]]:
    """Адреса IPv4 и IPv6 — по одному на адрес (без повторов на каждый вид сокета)."""
    return socket.getaddrinfo(name, None, 0, 0, socket.IPPROTO_TCP)


def ask4(name: str) -> Sequence[tuple[Any, ...]]:
    """Адреса только IPv4."""
    return socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)


def lookup(name: str, ask: Ask, *, timeout: float, thread: str) -> list[str]:
    """Адреса имени в порядке резолвера, запрос — в потоке `thread`; не уложился в `timeout` — `TimeoutError`, имя не
    по форме — `OSError`, отказ резолвера — как есть."""
    try:
        infos = bounded(ask, name, timeout=timeout, name=thread)
    except Late:
        raise TimeoutError(f"{name}: DNS не ответил за {timeout:g} с") from None
    except UnicodeError as e:
        raise OSError(f"{name}: имя не по форме") from e
    return [str(i[4][0]) for i in infos]


def plain(addrs: Iterable[str]) -> list[str]:
    """Адреса без зоны IPv6 и повторов, по порядку строк: набор таблицы не меняется от порядка ответа."""
    return sorted({str(a).split("%")[0] for a in addrs})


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
            got = plain(self._names.resolve(name))
        except (OSError, UnicodeError):                   # не разрешилось (в том числе имя не по форме кодека)
            return list(hit[1]) if hit is not None else []
        with self._lock:
            self._memo[name] = (now + self._ttl, got)
        return list(got)

    def fresh(self, names: Iterable[str]) -> dict[str, list[str]]:
        """Годные ответы памяти, без сети; имени без годного ответа здесь нет."""
        now = self._monotonic()
        with self._lock:
            return {n: list(hit[1]) for n in names if (hit := self._memo.get(n)) is not None and hit[0] > now}


__all__ = ["Ask", "Names", "Remembered", "TTL", "ask4", "ask_any", "lookup", "plain"]

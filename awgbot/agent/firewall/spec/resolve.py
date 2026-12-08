"""resolve.py — имена списка входа в адреса: память ответов на `TTL` и прежний ответ, когда DNS молчит.

Таблицу собирают и такт сверки, и экраны, а резолвер спрашивать на каждую сборку незачем. DNS не ответил
(порт отказал `OSError`) — прежний ответ, пусть и просроченный: моргнувший резолвер не должен запереть
администратора снаружи; прежнего нет — пусто (имя «не разрешается», держатся адреса принятой таблицы).
Неответ не запоминается: следующий вызов спросит снова. Часы — монотонные часы сборки.

Список спрашивается разом (`resolve_many`): годный ответ памяти — сразу, в сеть идут только промахи, каждый в
своём потоке. Срок порта — на одно имя, и подряд N молчащих имён стоили бы N сроков: чтение списка и такт
сверки упирались бы в свой потолок уже на двух. Потоки — только под промахи: сборка таблицы при всех именах в
памяти (обычный случай такта) их не заводит.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Final, Sequence

from awgbot.agent.firewall._net import Names

TTL: Final = 15 * 60                     # с — сколько ответ годен без нового запроса
_WORKERS: Final = 32                     # потоков на разрешение имён одного списка


def at_once(names: Sequence[str], resolve: Callable[[str], list[str]]) -> dict[str, list[str]]:
    """Адреса каждого имени; два и больше — разом, в потоках. Отказ `resolve` — наверх, как и по одному."""
    if len(names) < 2:
        return {n: list(resolve(n)) for n in names}
    with ThreadPoolExecutor(max_workers=min(len(names), _WORKERS), thread_name_prefix="awg-fw-allow") as pool:
        return {n: list(got) for n, got in zip(names, pool.map(resolve, names))}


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
        except OSError:
            return list(hit[1]) if hit is not None else []
        with self._lock:
            self._memo[name] = (now + self._ttl, got)
        return list(got)

    def resolve_many(self, names: Sequence[str]) -> dict[str, list[str]]:
        """Адреса каждого имени в порядке `names`; повторы — одним запросом."""
        order = list(dict.fromkeys(names))
        now = self._monotonic()
        got: dict[str, list[str]] = {}
        with self._lock:
            for n in order:
                hit = self._memo.get(n)
                if hit is not None and hit[0] > now:
                    got[n] = list(hit[1])
        got.update(at_once([n for n in order if n not in got], self.resolve))
        return {n: got[n] for n in order}


__all__ = ["Remembered", "TTL", "at_once"]

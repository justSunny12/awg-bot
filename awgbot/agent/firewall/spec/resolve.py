"""resolve.py — имена списка входа в адреса: память ответов на `TTL` и прежний ответ, когда DNS молчит.

Таблицу собирают и такт сверки, и экраны, а резолвер спрашивать на каждую сборку незачем. DNS не ответил
(порт отказал `OSError`) — прежний ответ, пусть и просроченный: моргнувший резолвер не должен запереть
администратора снаружи; прежнего нет — пусто (имя «не разрешается», держатся адреса принятой таблицы).
Неответ не запоминается: следующий вызов спросит снова. Часы — монотонные часы сборки.
"""
from __future__ import annotations

import threading
from typing import Callable, Final

from awgbot.agent.firewall._names import Names

TTL: Final = 15 * 60                     # с — сколько ответ годен без нового запроса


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


__all__ = ["Remembered", "TTL"]

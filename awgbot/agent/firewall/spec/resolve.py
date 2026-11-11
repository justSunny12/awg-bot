"""resolve.py — имена списка входа в адреса: с потолком ожидания и кэшем.

Кэш — один на процесс (уровень модуля), а не у экземпляра модуля: прежний слой
и модуль агента в одном процессе видят одни и те же ответы, и рестарт сборки
модуля не сбрасывает последний известный адрес имени.
"""
from __future__ import annotations

import socket
import time
from concurrent import futures
from typing import Any, Callable, Final, Sequence

# У getaddrinfo своего таймаута нет: при молчащем резолвере вызов уходит в
# системный (обычно 5 с на каждый nameserver в resolv.conf), а зовут его и такт
# сверки, и отрисовка раздела SSH — экран с кнопками просто замирал. Ждём
# ограниченно в отдельном потоке: не ответил вовремя — это ровно тот случай,
# на который рассчитан возврат прошлого значения, «DNS молчит».
TIMEOUT: Final = 3.0
TTL: Final = 15 * 60                                     # с — сколько ответ годен без нового запроса

# имя → (до какого момента `time.monotonic()` ответ годен, адреса)
CACHE: Final[dict[str, tuple[float, list[str]]]] = {}

# Ответ getaddrinfo: (семейство, тип, протокол, имя, (адрес, порт, …)).
AddrInfo = Sequence[tuple[Any, ...]]
Ask = Callable[[str], AddrInfo]

# Просроченный вызов бросаем на произвол: поток отвиснет сам, а ждавший в
# очереди снимается — к резолверу уже не пойдёт и свежих за собой не задержит.
_pool = futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="awg-fw-resolve")


def ask(host: str, timeout: float | None = None) -> AddrInfo:
    """`socket.getaddrinfo(host)` не дольше `timeout` (умолчание — `TIMEOUT`);
    не успел — `futures.TimeoutError`."""
    fut = _pool.submit(socket.getaddrinfo, host, None, proto=socket.IPPROTO_TCP)
    try:
        return fut.result(timeout=TIMEOUT if timeout is None else timeout)
    except futures.TimeoutError:
        fut.cancel()                                  # ещё в очереди — снят; уже идёт — отвиснет сам
        raise


def resolve(host: str, via: Ask | None = None) -> list[str]:
    """Адреса имени, отсортированные строками, без зоны IPv6. Годный ответ из
    кэша — без запроса; DNS не ответил — прошлый ответ (пусть и просроченный),
    а его нет — пусто. Неответ не кэшируется: следующий вызов спросит снова.
    `via` — чем спрашивать вместо `ask`."""
    now = time.monotonic()
    hit = CACHE.get(host)
    if hit and hit[0] > now:
        return hit[1]
    try:
        infos = (via or ask)(host)
        ips = sorted({str(i[4][0]).split("%")[0] for i in infos})
    except (socket.gaierror, OSError, futures.TimeoutError):
        # DNS не ответил: держим прошлое значение, а не роняем список входа —
        # иначе моргнувший резолвер запер бы администратора снаружи
        return hit[1] if hit else []
    CACHE[host] = (now + TTL, ips)
    return ips

"""evidence.py — улики вместо зонда: одна механика у сервера (маршрутизация, слоты шлюзов) и шлюза (монитор выхода
наружу).

Зонд наружу — строго периодический коннект в одну цель, то есть сигнатура. Поэтому сначала улики: вернувшийся через
линк трафик пользователей — доказательство пути, стоит ноль пакетов наружу. Спрос без ответа (в линк шлют, обратно
тихо) — зондировать сразу. Не ходит никто — зонд редкий и со сдвигом. Сервер смотрит на линк со своей стороны (ответы
— rx), шлюз — со своей (ответы — tx); остальное общее. Перезапуск интерфейса обнуляет счётчики — прежний замер не с
чем сравнивать: зонд.

Часы (`time.monotonic`) и сдвиг (`common.backoff.jitter`) — аргументами.
"""
from __future__ import annotations

from typing import Callable, Final, Generic, Literal, TypeVar

R = TypeVar("R")
Source = Literal["probe", "traffic", "cache"]     # откуда вердикт: зонд сейчас / доказан трафиком / прежний
THRESHOLD: Final = 4096                           # байт сверх своего канала, чтобы засчитать улику


class EvidenceProbe(Generic[R]):
    """Состояние одного линка: сырые счётчики прошлого шага и последний замер (результат зонда хранится как есть)."""

    def __init__(self, jitter: Callable[[float], float], threshold: int = THRESHOLD) -> None:
        self._jitter = jitter
        self.threshold = int(threshold)
        self._raw: tuple[int, int] | None = None
        self._seen: _Seen[R] | None = None

    def reset(self) -> None:
        """Забыть счётчики и замер (линк снят или переподнят)."""
        self._raw = None
        self._seen = None

    def verdict(self, now: float, rx: int, tx: int, *, minus: Callable[[int, int], tuple[int, int]],
                probe: Callable[[], R], every: float, on_traffic: Callable[[R], R], back_is_rx: bool,
                fresh: bool = True, again: Callable[[R], bool] = lambda _last: False) -> tuple[R, Source]:
        """(результат, источник). `rx`, `tx` — сырые счётчики линка; `minus` — они же за вычетом собственного
        канала (снимки, ответы, фиды идут тем же линком); `probe` — зонд; `every` — секунд между зондами в простое
        (0 — каждый шаг; срок сдвигается `jitter`); `on_traffic(prev)` — каким становится результат, когда путь
        доказан трафиком (срок зонда отодвигается, как после зонда); `back_is_rx` — по какому счётчику приходят
        ответы; `fresh` — улика засчитывается только при живом рукопожатии (сервер), шлюзу — всегда;
        `again(последний результат)` — зондировать, не дожидаясь срока простоя (улика трафиком и тут сильнее
        зонда); не назван — срок простоя один при любом результате."""
        last_raw = self._raw
        self._raw = (rx, tx)
        restarted = last_raw is not None and (rx < last_raw[0] or tx < last_raw[1])
        rx, tx = minus(rx, tx)
        seen = self._seen

        def _probe() -> tuple[R, Source]:
            result = probe()
            self._seen = _Seen(rx, tx, result, now + self._jitter(every))
            return result, "probe"

        if seen is None or restarted:
            return _probe()
        d_rx, d_tx = rx - seen.rx, tx - seen.tx
        returned = (d_rx if back_is_rx else d_tx) > self.threshold
        demand = (d_tx if back_is_rx else d_rx) > self.threshold
        if returned and fresh:
            # срок зонда отодвигаем, как после зонда: улика сильнее пробы; иначе первый же шаг после конца трафика
            # уходил бы зондом, а конец трафика — обычный вечер, а не отказ
            seen.rx, seen.tx, seen.result, seen.next = rx, tx, on_traffic(seen.result), now + self._jitter(every)
            return seen.result, "traffic"
        if demand or every <= 0 or now >= seen.next or again(seen.result):
            return _probe()
        seen.rx, seen.tx = rx, tx
        return seen.result, "cache"


class _Seen(Generic[R]):
    """Последний замер: счётчики за вычетом своего канала, результат и срок следующего зонда."""

    def __init__(self, rx: int, tx: int, result: R, next_at: float) -> None:
        self.rx, self.tx, self.result, self.next = rx, tx, result, next_at


__all__ = ["EvidenceProbe", "R", "Source", "THRESHOLD"]

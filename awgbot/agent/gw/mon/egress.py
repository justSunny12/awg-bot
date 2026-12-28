"""egress.py — выход наружу через канал шлюза (провайдер площадки, не туннель): улики и проба.

Зонд — коннект с адреса локальной сети к двум фиксированным целям; тик за тиком это ровно тот маячок, про
который мы сами пишем «строго периодический коннект — сигнатура». Поэтому сначала улики (`wire/live/evidence`,
одна механика с сервером): вырос tx линка сверх собственного канала — ответы из интернета дошли и ушли
пользователям. Подделать улику служебным нечем: в линк агент шлёт только ответы пользователям, слова канала
(их байты вычитаются) да keepalive, свой трафик к Telegram он гонит аплинком. Не ходит никто — зонд редкий
(`app.gateway.egress_idle_multiplier` периодов монитора) и со сдвигом. Последняя проба не прошла — срока простоя нет:
следующий замер пробует заново (улики обратного трафика по-прежнему сильнее пробы). Серию тревоги двигает только
новый замер, и в простое вторая неудача иначе ждала бы весь срок.

Две цели: один внешний хост сам по себе точка отказа, и его заминка выглядела бы как отвал канала. Цели
независимы — к ним ходят разом, первый ответ и есть результат: последовательно при лежащем канале такт держал бы
поток 2 × `EGRESS_PROBE_S`.

Счётчиков линка нет (служба хоста не ответила) — улики не кормятся нулями: замер без улик (`blind`).
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Final

from awgbot.agent.gw.mon.model import (EGRESS_IDLE_MULTIPLIER, EGRESS_PORT, EGRESS_PROBE_S, EGRESS_RETURN_BYTES,
                                       EGRESS_TARGETS, MONITOR_MINUTES, EgressBy)
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.wire.live.evidence import EvidenceProbe
from awgbot.common.backoff import jitter

Dial = Callable[[str, int, float], None]
Measured = tuple[bool, float | None]             # (выход есть, мс удачного коннекта последней пробы)
DEFAULT_TARGETS: Final = ("77.88.8.8", "8.8.8.8")


class Egress:
    def __init__(self, *, conf: Conf, dial: Dial, monotonic: Callable[[], float],
                 spread: Callable[[float], float] = jitter) -> None:
        self._conf: Final = conf
        self._dial: Final = dial
        self._monotonic: Final = monotonic
        self._evidence: Final = EvidenceProbe[Measured](spread, threshold=EGRESS_RETURN_BYTES)
        self._lock: Final = threading.Lock()
        self._last: Measured | None = None

    def _targets(self) -> tuple[list[str], int]:
        raw = self._conf.get(EGRESS_TARGETS)
        targets = [str(t) for t in raw if str(t).strip()] if isinstance(raw, (list, tuple)) else []
        return targets or list(DEFAULT_TARGETS), int(self._conf.get(EGRESS_PORT))

    def _one(self, host: str, port: int) -> float | None:
        t0 = self._monotonic()
        try:
            self._dial(host, port, float(EGRESS_PROBE_S))
        except OSError:
            return None
        return round((self._monotonic() - t0) * 1000, 1)

    def probe(self) -> float | None:
        """Живая проба: мс первого удачного коннекта; никто не ответил — `None`."""
        targets, port = self._targets()
        if len(targets) == 1:
            return self._one(targets[0], port)
        pool = ThreadPoolExecutor(max_workers=len(targets))
        try:
            futs = [pool.submit(self._one, h, port) for h in targets]
            for f in as_completed(futs):
                ms = f.result()
                if ms is not None:
                    return ms
            return None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def idle_seconds(self) -> float:
        """Секунд между зондами, когда через линк не ходит никто; 0 — зондировать каждый замер."""
        return int(self._conf.get(MONITOR_MINUTES)) * 60 * float(self._conf.get(EGRESS_IDLE_MULTIPLIER) or 0)

    def verdict(self, rx: int, tx: int, minus: Callable[[int, int], tuple[int, int]]) -> tuple[bool, float | None,
                                                                                             EgressBy]:
        """(есть ли выход наружу, мс последней пробы, чем доказано) по сырым счётчикам линка; `minus` — они же за
        вычетом собственного канала."""
        def _probe() -> Measured:
            ms = self.probe()
            return ms is not None, ms

        def _on_traffic(prev: Measured) -> Measured:
            return True, prev[1]

        def _failed(last: Measured) -> bool:
            return not last[0]

        with self._lock:
            (ok, ms), src = self._evidence.verdict(self._monotonic(), rx, tx, minus=minus, probe=_probe,
                                                   every=self.idle_seconds(), on_traffic=_on_traffic,
                                                   back_is_rx=False, again=_failed)
            self._last = (ok, ms)
        return ok, ms, src

    def blind(self) -> tuple[bool, float | None, EgressBy]:
        """Счётчики линка не прочитаны: улики не трогаются (нули — не счётчики: следующий замер счёл бы рост от нуля
        трафиком пользователей). Вердикт — прежний (`cache`), прежнего нет — живая проба; зонд в простое не
        ускоряется."""
        with self._lock:
            last = self._last
        if last is not None:
            return last[0], last[1], "cache"
        ms = self.probe()
        with self._lock:
            self._last = self._last or (ms is not None, ms)
        return ms is not None, ms, "probe"


__all__ = ["DEFAULT_TARGETS", "Dial", "Egress", "Measured"]

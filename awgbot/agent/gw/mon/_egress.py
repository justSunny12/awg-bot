"""_egress.py — выход наружу через канал шлюза (провайдер площадки, не туннель)."""
from __future__ import annotations

import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon

# Обратный трафик пользователей в линк — улика сильнее зонда: он доказывает,
# что канал шлюза дошёл до интернета и ответы вернулись. Подделать его
# служебным нечем: в линк агент шлёт только ответы пользователям да keepalive в
# 32 байта, свой трафик к Telegram он гонит аплинком.
_EGRESS_RETURN_BYTES: Final = 4096


def egress_probe(m: "Mon") -> float | None:
    """TCP-коннект к российскому и к зарубежному адресу через default-маршрут
    (канал шлюза, не туннель). Возвращает время первого удачного, мс;
    None — никто не ответил. Две цели: один внешний хост сам по себе точка
    отказа, и его заминка выглядела бы как отвал канала."""
    settings = m.p.settings
    targets = [str(t) for t in (settings.get("app.gateway.egress_targets", None)
                                or ["77.88.8.8", "8.8.8.8"])]
    port = int(settings.get("app.gateway.egress_port", 53))
    if len(targets) == 1:
        return egress_one(targets[0], port)
    # Цели независимы — ходим ко всем разом, первый ответ и есть результат:
    # последовательно при лежащем канале тик держал поток 2 × 3 с.
    pool = ThreadPoolExecutor(max_workers=len(targets))
    try:
        futs = [pool.submit(egress_one, h, port) for h in targets]
        for f in as_completed(futs):
            ms = f.result()
            if ms is not None:
                return ms
        return None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def egress_idle_seconds(m: "Mon") -> float:
    """Секунд между зондами наружу, когда через линк не ходит никто;
    0 — зондировать каждый тик (как было)."""
    settings = m.p.settings
    mins = settings.get_int("app.gateway.monitor_minutes", 3)
    return mins * 60 * float(settings.get("app.gateway.egress_idle_multiplier", 4) or 0)


def minus_channel(m: "Mon", link_rx: int, link_tx: int) -> tuple[int, int]:
    """Счётчики линка за вычетом собственного канала (снимки, ответы,
    фиды): иначе ответ канала серверу сходил бы за ответы из
    интернета, ушедшие пользователям, и выход наружу доказывался бы трафиком,
    который никуда наружу не ходил."""
    return m.p.hooks.channel.minus(0, link_rx, link_tx)


def egress_verdict(m: "Mon", link_rx: int, link_tx: int) -> tuple[bool, float | None, str]:
    """(есть ли выход наружу, мс последнего замера, чем доказано:
    трафик | проба | кэш) — domain/evidence.EvidenceProbe, одна механика с
    сервером. Зонд — коннект с адреса локальной сети к двум фиксированным
    целям, тик за тиком — ровно тот маячок, про который мы сами пишем
    «строго периодический коннект — сигнатура»; поэтому сначала улики:
    вырос tx линка — ответы из интернета дошли и ушли пользователям."""
    mem = m.p.mem
    ep = mem.get("_egress_probe")
    if ep is None:
        ep = m.p.evidence.probe(_EGRESS_RETURN_BYTES)
        mem.put("_egress_probe", ep)

    def _probe() -> tuple[bool, float | None]:
        ms = m.p.hooks.egress_probe()
        return ms is not None, ms

    def _minus(rx: int, tx: int) -> tuple[int, int]:
        return minus_channel(m, rx, tx)

    def _on_traffic(prev: Any) -> tuple[bool, Any]:
        return True, prev[1]

    (ok, ms), src = ep.verdict(link_rx, link_tx, minus=_minus, probe=_probe,
                               every=egress_idle_seconds(m),
                               on_traffic=_on_traffic, back_is_rx=False)
    return ok, ms, {"probe": "проба", "traffic": "трафик", "cache": "кэш"}[src]


def egress_one(host: str, port: int) -> float | None:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=3.0):
            return round((time.monotonic() - t0) * 1000, 1)
    except OSError:
        return None

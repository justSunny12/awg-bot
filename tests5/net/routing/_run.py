"""Общие шаги тестов такта живости: такт со сдвигом часов, такт с действием после зондов, стенд с одним слотом.

`_make.py` — стенд целиком и на пределе длины, поэтому шаги сценариев — здесь.
"""
from __future__ import annotations

from typing import Any, Callable

from awgbot.agent.routing.live import probes

from ._make import ON, World, slot

LIVE = "routing.liveness"


def tick(w: World, k: int = 1) -> None:
    """`k` тактов живости, перед каждым часы стенда — на 31 с вперёд."""
    for _ in range(k):
        w.clock.shift(seconds=31)
        w.tick(LIVE)


def after_probes(monkeypatch: Any, fn: Callable[[], None], run_tick: Callable[[], None]) -> None:
    """Такт `run_tick`, в котором `fn` ложится после замеров, до замка переключения."""
    probe_all = probes.all_slots

    def run(c: Any, found: Any, act: Any) -> Any:
        got = probe_all(c, found, act)
        fn()
        return got
    monkeypatch.setattr(probes, "all_slots", run)
    run_tick()
    monkeypatch.setattr(probes, "all_slots", probe_all)


def one(make: Callable[..., World]) -> World:
    """Один пригодный слот, жив, несёт трафик; три такта позади."""
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.admin(1)
    w.run_start()
    tick(w, 3)
    return w


__all__ = ["LIVE", "after_probes", "one", "tick"]

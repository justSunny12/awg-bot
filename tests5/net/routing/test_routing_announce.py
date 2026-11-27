"""Слова такта живости о своих слотах: недоступность несущего без замены и его возврат, «шлюз отвечает, а наружу
нет», молчание резервного слота и его возврат.

Цена ошибки: о недоступности доступа через шлюзы сказано на каждом такте или не сказано вовсе; молчащий
резервный слот тревожит раньше, чем молчит всё окно, повторяется каждым тактом или о его возврате сказано до
серии хороших замеров.
"""
from __future__ import annotations

from ._make import ON, seen as _seen, two as _two

DOWN = "evt_regionalRouting_unavailable"
STANDBY_DOWN, STANDBY_UP = "evt_regionalRouting_standby_down", "evt_regionalRouting_standby_up"


def test_a_carrying_slot_down_without_an_alternative_is_said_and_its_return_too(make):
    w = _two(make, alive=(1, 2))
    w.events("routing").clear()
    w.route.alive = set()
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    down = _seen(w, DOWN)
    assert [e.variant for e in down] == ["gateway_down"], "о недоступном доступе через шлюзы сказано не один раз"
    assert [s["id"] for s in down[0].fields.get("also") or []] == [2], "молчащий второй слот не назван"
    w.route.alive = {1, 2}
    for _ in range(6):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert [e.variant for e in _seen(w, "evt_regionalRouting_restored")] == ["gateway_up"]


def test_a_carrying_slot_without_a_way_out_and_no_alternative_is_no_path(make):
    w = _two(make, settings={**ON, "app.routing.probe_idle_multiplier": 0})
    w.events("routing").clear()
    w.route.alive, w.route.shaking = set(), {1, 2}
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert [e.variant for e in _seen(w, DOWN)] == ["no_path"]


def test_a_silent_standby_slot_is_said_once_and_its_return_once(make):
    w = _two(make)
    w.events("routing").clear()
    window = w.rt.monitor().window
    w.route.alive = {1}

    def ticks(n: int) -> None:
        # шаг больше периода замера резервного: каждый такт даёт ему ровно один замер
        for _ in range(n):
            w.clock.shift(seconds=301)
            w.tick("routing.liveness")

    ticks(window - 1)
    assert _seen(w, STANDBY_DOWN) == [], "о резервном сказано раньше, чем молчит всё окно"
    ticks(1)
    assert len(_seen(w, STANDBY_DOWN)) == 1, "молчит всё окно — не сказано"
    ticks(window)
    assert len(_seen(w, STANDBY_DOWN)) == 1, "о молчащем резервном сказано снова"
    w.route.alive = {1, 2}
    ticks(2)
    assert _seen(w, STANDBY_UP) == [], "ожил раньше серии хороших замеров"
    ticks(1)
    assert len(_seen(w, STANDBY_UP)) == 1
    ticks(3)
    assert len(_seen(w, STANDBY_UP)) == 1
    assert _seen(w, DOWN) == [], "молчание резервного при живом несущем сказано недоступностью"

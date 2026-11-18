"""Слова такта живости о несущем трафик слоте и запасные слоты: недоступность без замены и возврат, «шлюз отвечает,
а наружу нет», запасной слот в выборе, его молчание и возврат, слот «шлюзы второго сервера», правило линка пары.

Цена ошибки: о недоступности доступа через шлюзы сказано на каждом такте или не сказано вовсе; молчащий запасной
слот тревожит раньше, чем молчит всё окно; о шлюзах второго сервера сразу два письма (резерва и модуля); трафик
второго сервера идёт через шлюзы этого сервера без согласия пары.
"""
from __future__ import annotations

from ._make import ON, seen as _seen, two as _two

DOWN = "evt_regionalRouting_unavailable"


def test_a_spare_slot_takes_part_in_the_choice(make):
    from awgbot.agent.routing.model import SpareRoute
    w = _two(make)
    w.spare.reset("slots").answer("slots", [SpareRoute(slot=29, link="awg-pair", via=None)])
    w.spare.reset("verdict").answer("verdict", "ok")
    w.tick("routing.liveness")
    spare = [h for h in w.rt.slots() if h.spare]
    assert [h.slot for h in spare] == [29], "запасной слот не участвует в выборе"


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


def test_a_silent_spare_is_said_once_and_its_return_once(make):
    from awgbot.agent.routing.model import SpareRoute
    w = _two(make)
    w.spare.reset("slots").answer("slots", [SpareRoute(slot=30, link="awg-zone", via="192.0.2.254")])
    w.spare.reset("verdict").answer("verdict", "down")
    w.events("routing").clear()
    window = w.rt.monitor().window

    def ticks(n: int) -> None:
        for _ in range(n):
            w.tick("routing.liveness")
            w.clock.shift(seconds=31)

    ticks(window - 1)
    assert _seen(w, "evt_regionalRouting_standby_down") == [], "о запасном сказано раньше, чем молчит всё окно"
    ticks(1)
    assert len(_seen(w, "evt_regionalRouting_standby_down")) == 1, "молчит всё окно — не сказано"
    ticks(window)
    assert len(_seen(w, "evt_regionalRouting_standby_down")) == 1, "о молчащем запасном сказано снова"
    w.spare.reset("verdict").answer("verdict", "ok")
    ticks(2)
    assert _seen(w, "evt_regionalRouting_standby_up") == [], "ожил раньше серии хороших замеров"
    ticks(1)
    assert len(_seen(w, "evt_regionalRouting_standby_up")) == 1
    ticks(3)
    assert len(_seen(w, "evt_regionalRouting_standby_up")) == 1


def test_the_spare_of_the_second_server_is_not_said_by_routing(make):
    """Как в 4.2.0: о слоте «шлюзы второго сервера» (29) объявляет резерв — молчащий, он строка карточки, не
    слово модуля."""
    from awgbot.agent.routing.model import SpareRoute
    w = _two(make)
    w.spare.reset("slots").answer("slots", [SpareRoute(slot=29, link="awg-pair", via=None)])
    w.spare.reset("verdict").answer("verdict", "down")
    w.events("routing").clear()
    for _ in range(14):
        w.tick("routing.liveness")
        w.clock.shift(seconds=301)
    assert _seen(w, "evt_regionalRouting_standby_down") == []


def test_a_carrying_slot_without_a_way_out_and_no_alternative_is_no_path(make):
    w = _two(make, settings={**ON, "app.routing.probe_idle_multiplier": 0})
    w.events("routing").clear()
    w.route.alive, w.route.shaking = set(), {1, 2}
    for _ in range(12):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert [e.variant for e in _seen(w, DOWN)] == ["no_path"]


def test_the_rule_of_the_pair_link_follows_the_spare_port(make):
    """Порт `Spare.pair`: пара даёт шлюзы этому серверу — правило линка пары ставится сразу, как пара сменилась;
    `None` (пары нет или резерв не согласен) — снимается."""
    from awgbot.agent.routing.model import PairHop
    w = _two(make)
    peers = [a["peer4"] for op, a in w.route.journal if op == "route.rfpeer_put"]
    assert peers and set(peers) == {None}, "без пары правило линка пары стоит"
    w.spare.reset("pair").answer("pair", PairHop(link="awg-pair", peer4="203.0.113.2"))
    w.route.journal.clear()
    w.tick("routing.liveness")
    assert [a["peer4"] for op, a in w.route.journal if op == "route.rfpeer_put"] == ["203.0.113.2"]
    w.route.journal.clear()
    w.tick("routing.liveness")
    assert w.route.ops("route.rfpeer_put") == [], "правило линка пары ставится каждым тактом"
    w.spare.reset("pair").answer("pair", None)
    w.tick("routing.liveness")
    assert [a["peer4"] for op, a in w.route.journal if op == "route.rfpeer_put"] == [None]

"""Прежний основной после финала переезда (`peers.former`) обвязке не виден: самопроверка спрашивает факты только
по подсетям обслуживаемых интерфейсов, разметка — тоже.

Цена ошибки: самопроверка искала бы маршрут в подсеть погашенного интерфейса и била ложную тревогу на каждом
завершении переезда.
"""
from __future__ import annotations

from awgbot.agent.peers.model import Iface

from ._make import ON, SUBNET, slot

OLD_SUBNET = "198.51.100.0/24"


def test_the_selfcheck_and_the_hooks_do_not_see_the_former_main(make):
    w = make(settings=dict(ON), slots=[slot(1, preferred=True), slot(2)])
    w.route.alive = {1, 2}
    w.former = [Iface(name="awg9", role="old", subnet=OLD_SUBNET, port=None, declared=None)]
    w.admin(1)
    w.run_start()
    for _ in range(4):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    assert OLD_SUBNET not in w.route.hooks and str(SUBNET) in w.route.hooks, w.route.hooks
    got = w.rt.engine()
    asked = [tuple(a["subnets"]) for op, a in w.route.journal if op == "route.facts"]
    assert asked, "стенд: самопроверки не было"
    assert all(OLD_SUBNET not in s and str(SUBNET) in s for s in asked), asked
    assert got.layer is None, got

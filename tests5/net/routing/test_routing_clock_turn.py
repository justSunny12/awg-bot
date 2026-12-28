"""Часы сервера перевели: доступ через шлюзы остаётся на своём шлюзе, а шлюз, умерший в миг перевода, сменяется в прежний
срок.

Рукопожатия идут через настоящие факты `peers`; ядро подставное и помнит час хоста, каким он был в миг рукопожатия.

Цена ошибки: поправка часов сервера сама перекладывает трафик пользователей на резервный шлюз, и обратно он не
возвращается.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from awgbot.agent.peers.facts import Facts
from awgbot.agent.routing.live import window
from awgbot.agent.routing.store import ACTIVE
from awgbot.agent.routing.store import SWITCHED as SWITCHED_AT
from awgbot.core.iface.model import PeerState

from ._make import World, seen
from .test_routing_replacing import DOWN, STANDBY_DOWN, SWITCHED, Run

TURNS = [(600,), (3600,), (-600,), (-3600,), (600, 3600), (3600, -3600)]


class Shaken(Run):
    """Два слота; рукопожатие каждого живого — раз в четыре такта (около двух минут), как у ядра."""

    def __init__(self, make):
        super().__init__(make)
        self.at: dict[str, int] = {}
        self.n = 0
        clock = self.w.clock
        host = SimpleNamespace(show=lambda iface: (PeerState(
            pub="DUMMY", endpoint=None, allowed=(), handshake=self.at.get(iface), rx=0, tx=0, keepalive=None),))
        facts = Facts(lanes=None, host=host, clock=clock.clock)
        self.w.slots._script.reset("link_state")
        self.w.slots.answer_with("link_state", lambda slot: replace(
            self.w._link_state(slot), handshake=facts.show(str(int(slot)))[0].handshake))

    def tick(self, k: int = 1) -> None:
        for _ in range(k):
            if self.n % 4 == 0:
                self.at.update({str(s): int(self.w.clock.now().timestamp()) for s in self.w.route.alive})
            self.n += 1
            super().tick()

    def said(self) -> list[str]:
        return [k for k in (SWITCHED, DOWN, STANDBY_DOWN) if seen(self.w, k)]


def _settled(make) -> Shaken:
    r = Shaken(make)
    r.tick(6)
    r.w.events("routing").clear()
    assert r.c.mem.verdicts == {1: "ok", 2: "ok"} and r.c.store.get(ACTIVE) == "1"
    return r


@pytest.mark.parametrize("turns", TURNS)
def test_a_turn_with_live_gateways_moves_nothing(make, turns):
    r = _settled(make)
    for step in turns:
        r.w.clock.turn(step)
        r.tick()
        assert r.c.mem.verdicts == {1: "ok", 2: "ok"}
    r.tick(12)
    assert r.said() == [] and r.c.store.get(ACTIVE) == "1"


def _ticks_to_switch(make, turns) -> int:
    r = _settled(make)
    r.w.route.alive = {2}
    r.w.route.shaking = set()
    for step in turns:
        r.w.clock.turn(step)
    for n in range(1, 30):
        r.tick()
        if r.c.store.get(ACTIVE) == "2":
            return n
    raise AssertionError("умерший шлюз не сменён")


@pytest.mark.parametrize("turns", TURNS)
def test_a_gateway_dead_since_the_turn_is_replaced_in_its_usual_time(tmp_path, turns):
    def at(name):
        (tmp_path / name).mkdir()
        return lambda **kw: World(tmp_path / name, **kw)
    assert _ticks_to_switch(at("turned"), turns) == _ticks_to_switch(at("plain"), ())


def test_a_clock_set_back_does_not_forbid_the_next_switch(make):
    """Прошлое переключение — «в будущем»: интервал автомата не растягивается на величину перевода."""
    r = _settled(make)
    r.c.store.put(SWITCHED_AT, r.w.clock.moment())
    r.w.clock.shift(minutes=5)
    assert window.interval_ok(r.c) is False
    r.w.clock.shift(minutes=6)
    assert window.interval_ok(r.c) is True
    r.w.clock.turn(-86400)
    assert window.interval_ok(r.c) is True

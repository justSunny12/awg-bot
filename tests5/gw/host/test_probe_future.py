"""Рукопожатие позже часов хоста (их перевели назад): ни у линка, ни у его пира, ни у аплинка — не свежее.

Цена ошибки: линк мёртв, а момент из будущего держит его «живым», пока часы не догонят, — мёртвый конфиг принят,
прежний не возвращается, тревоги нет.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.gw.host.probe import reads
from tests5.kit.clock import FakeClock

MAX_AGE = 180


class _Host:
    """Один пир с рукопожатием в момент `at`."""

    def __init__(self, at: int) -> None:
        self.at = at

    def show(self, _name):
        return (SimpleNamespace(pub="k", endpoint=None, allowed=(), handshake=self.at, rx=1, tx=2, keepalive=25),)

    def live_addrs(self, _name):
        return ()

    def handshake(self, _name):
        return SimpleNamespace(present=True, at=self.at)


@pytest.mark.parametrize("ago, fresh", [(-3600, False), (-2, False), (0, True), (MAX_AGE, True), (MAX_AGE + 1, False)])
def test_only_a_handshake_of_the_past_is_fresh(ago, fresh):
    clock = FakeClock().clock
    host = _Host(int(clock.now().timestamp()) - ago)
    link, peer = reads.link(host, "awg-link", clock, MAX_AGE, ("2026-01", 0, 0))
    assert (link.alive, link.handshake) == (fresh, "fresh" if fresh else "stale")
    assert peer is not None and peer.alive is fresh
    got, age = reads.handshake(host, "awg-up", clock, MAX_AGE)
    assert got == ("fresh" if fresh else "stale") and (age is None) is (ago < 0)

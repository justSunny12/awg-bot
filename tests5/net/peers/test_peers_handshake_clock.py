"""`peers.show` и `peers.link_live`: рукопожатие — в нынешних часах хоста, перевод часов его возраста не меняет.

Отсюда рукопожатие берут живость канала, зонды доступа через шлюзы и «на связи» устройств: ошибка здесь — ложное «не на
связи» у всех сразу.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.core.iface.model import PeerState

from ._make import MAIN, key, peers_stand

A, B = key(0x41), key(0x42)


def _peer(pub: str, at: int | None) -> PeerState:
    return PeerState(pub=pub, endpoint=None, allowed=(), handshake=at, rx=1, tx=2, keepalive=None)


@pytest.mark.parametrize("step", [600, 3600, -600, -3600])
def test_the_step_of_the_host_clock_keeps_the_age_of_a_handshake(tmp_path, step):
    st, ports = peers_stand(tmp_path)
    clock, shaken = st.clock, int(st.clock.now().timestamp())
    ports.scene.host.reset("iface.show").answer_with("iface.show", lambda iface: (_peer(A, shaken), _peer(B, None)))

    def ages():
        got = {str(p.pub): p.handshake for p in st.api.show(MAIN)}
        link = st.api.link_live(MAIN)
        assert link.handshake == got[A] and (link.rx, link.tx) == (1, 2)
        assert got[B] is None, "рукопожатия не было, а момент назван"
        return clock.now() - clock.clock.parse(got[A])

    clock.shift(seconds=40)
    assert ages() == timedelta(seconds=40)
    clock.turn(step)
    assert ages() == timedelta(seconds=40)
    clock.shift(seconds=700)
    assert ages() == timedelta(seconds=740), "настоящее молчание после перевода не видно"

"""Такт следования за адресом читает рукопожатия аплинка и линка одним вопросом службе хоста.

Цена ошибки: два запуска программы в минуту ради «всё свежо»; общее чтение не ответило — а такт счёл туннели мёртвыми и
пошёл в DNS или сменил порт живому; интерфейса нет в общем ответе — и молчащий аплинк перестал лечиться.
"""
from __future__ import annotations

from collections import Counter

import pytest

from awgbot.agent.gw.host.follow import REBIND_FIRST_S

from ._make import LINK_IF, MOVED_IP, NAME, SRV_PUB, UPLINK_IF, UPLINK_SRV, Scene, host_stand, refusal

JOB = "gw.host.follow"
READS = ("iface.show", "iface.handshake", "iface.handshakes")


def _spent(st, scene) -> Counter[str]:
    before = len(scene.ops())
    st.tick(JOB)
    return Counter(scene.ops()[before:])


def test_a_tick_of_two_living_tunnels_is_one_reading_of_the_kernel(tmp_path):
    st, scene = host_stand(tmp_path)
    for _ in range(3):
        got = _spent(st, scene)
        assert {op: got[op] for op in READS if got[op]} == {"iface.handshakes": 1}, got
        scene.link_age(100)
        scene.uplink_age(100)
    assert scene.dns.lookups == [] and scene.peer_sets == [] and scene.rebinds == []


def test_a_silent_link_is_read_again_with_its_peer_and_the_living_uplink_is_not(tmp_path):
    scene = Scene()
    scene.link_age(600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    got = _spent(st, scene)
    assert scene.peer_sets == [(LINK_IF, SRV_PUB, f"{MOVED_IP}:51821")]
    assert got["iface.handshake"] == 0 and got["iface.show"] == 2, got      # пир — и он же ещё раз под замком


def test_an_unanswered_common_reading_asks_each_tunnel_and_touches_no_living_one(tmp_path):
    """Общее чтение не ответило — не «мёртвы»: каждый туннель спрашивается своим вопросом."""
    st, scene = host_stand(tmp_path)
    scene.fail("iface.handshakes", refusal("iface.handshakes", "failed", "exit"))
    got = _spent(st, scene)
    assert (got["iface.handshake"], got["iface.show"]) == (1, 1), got
    assert scene.dns.lookups == [] and scene.peer_sets == [] and scene.rebinds == []


@pytest.mark.parametrize("common", ["refused", "unlisted"])
def test_a_silent_uplink_is_healed_without_the_common_reading(tmp_path, common):
    """Служба хоста не ответила или промолчала об интерфейсе — молчащий аплинк всё равно идёт за именем."""
    scene = Scene()
    scene.uplink_age(600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    if common == "refused":
        scene.fail("iface.handshakes", refusal("iface.handshakes", "unavailable", "connect"))
    else:
        scene.host.reset("iface.handshakes").answer("iface.handshakes", ())
    st.tick(JOB)
    assert scene.peer_sets == [(UPLINK_IF, UPLINK_SRV, f"{MOVED_IP}:51820")]


def test_when_nothing_is_told_nothing_is_decided(tmp_path):
    """Не ответили ни общее чтение, ни поимённые: ни DNS, ни адреса, ни порта — и срок смены порта не начат."""
    scene = Scene()
    scene.uplink_age(600)
    scene.link_age(600)
    st, _ = host_stand(tmp_path, scene)
    for _ in range(3):
        for op in READS:
            scene.fail(op, refusal(op, "unavailable", "connect"))
        st.tick(JOB)
        scene.clock.shift(seconds=REBIND_FIRST_S * 2)
    assert scene.dns.lookups == [] and scene.peer_sets == [] and scene.rebinds == []

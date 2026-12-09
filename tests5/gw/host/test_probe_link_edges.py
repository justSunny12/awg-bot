"""Линк обхода на границах: «жив» у линка и его пира — одно правило в целых секундах; отказ чтения адреса линка —
«не узнать», а не «адреса нет».

Цена ошибки: в одном обходе «линк жив, пир нет» на границе срока; отказ службы хоста на чтение адреса принят за
«адреса нет» — сосед пересчитывает подсети туннеля без /30 линка и закрывает SSH с его адресов на такт.
"""
from __future__ import annotations

from ._make import Scene, host_stand, refusal


def test_the_peer_is_alive_by_the_same_whole_seconds_as_the_link(tmp_path):
    scene = Scene()
    st, _ = host_stand(tmp_path, scene, settings={"app.gateway.handshake_max_age": 120})
    st.clock.shift(seconds=0.5)
    scene.link_age(120)                                 # ровно на пороге в целых секундах, полсекунды сверху
    probe = st.api.probe()
    assert probe.link.alive is True and probe.peer is not None
    assert probe.peer.alive is True, "линк жив, а пир того же обхода — нет"
    peer = st.api.link_peer()
    assert peer is not None and peer.alive is True


def test_an_unread_link_address_is_unknown_not_absent(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.probe().link.addr_unread is False
    scene.fail("iface.live_addrs", refusal("iface.live_addrs", "unavailable", "connect"), times=10)
    link = st.api.probe().link
    assert link.addr is None and link.addr_unread is True

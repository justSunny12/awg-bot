"""Обход отдаёт соседям строки юнита и пир линка — из тех же чтений, что и свои факты.

Цена ошибки: соседи такта перечитывают строки юнита и пир линка сами — лишние обращения к службе хоста каждым тактом
в покое; обход, принявший отказ чтения за «строк нет», — сосед решает «VPN-транзит выключен» и снимает своё.
"""
from __future__ import annotations

import pytest

from ._make import LINK_IF, Scene, host_stand, refusal


def _probe(st, scene):
    env, show = len(scene.calls("link.gw_env")), len(scene.calls("iface.show"))
    probe = st.api.probe()
    links = [c for c in scene.calls("iface.show")[show:] if c["iface"] == LINK_IF]
    return probe, len(scene.calls("link.gw_env")) - env, len(links)


def test_the_walk_hands_on_the_unit_lines_and_the_link_peer_from_its_own_reads(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.link_age(40)
    probe, env_reads, show_reads = _probe(st, scene)
    assert (env_reads, show_reads) == (1, 1), "обход перечитал строки юнита или пир линка"
    assert probe.env == st.api.env()
    assert probe.peer is not None and probe.peer == st.api.link_peer()
    assert probe.peer.alive is probe.link.alive and probe.peer.handshake == probe.link.handshake_at


def test_unit_lines_not_read_are_none_not_empty(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_env", refusal("link.gw_env", "unavailable", "connect"), times=10)
    probe = st.api.probe()
    assert probe.env is None


@pytest.mark.parametrize("how", ["absent", "two_peers", "unread"])
def test_no_single_peer_is_none_and_a_refusal_is_told_by_the_link(tmp_path, how):
    scene = Scene()
    if how == "absent":
        scene.link_present = False
    elif how == "two_peers":
        scene.link_peers = 2
    st, _ = host_stand(tmp_path, scene)
    if how == "unread":
        scene.fail("iface.show", refusal("iface.show", "unavailable", "connect"))
    probe = st.api.probe()
    assert probe.peer is None
    want = {"absent": "absent", "two_peers": "never", "unread": "unknown"}[how]
    assert probe.link.handshake == want

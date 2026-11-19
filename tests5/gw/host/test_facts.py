"""Несекретные факты обхода в `Plumbing` (интерфейс локальной сети и причина неприменённого раздела, подсети интерфейса
маршрута по умолчанию, штамп договора линка) и суждение «линк жив» у пира линка (`LinkPeer.alive`).

Цена ошибки: соседи читают эти факты сами — второе чтение за такт и расхождение с обходом; «не узнать» отдано пустым
списком подсетей — SSH-доступ снимает локальную сеть с набора, документ пропускает пересечение `AllowedIPs`; штамп
договора линка тянет за собой секретный конфиг в снимок; порог «линк жив» у соседа своей копией — поиск рабочего
конфига судит не тем правилом, что монитор.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.core.route.model import DefaultRoute

from ._make import LAN, LAN6, LAN_IF, LINK_PRIV, ROUTER, Scene, host_stand, make_probe


# ── интерфейс локальной сети и причина неприменённого раздела ────────────────
def test_the_probe_names_the_lan_interface_and_the_failed_section(tmp_path):
    scene = Scene()
    scene.state = replace(scene.state, lan_if="br0", lan_fail="lan_port53")
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe().plumbing
    assert (p.lan_if, p.lan_fail) == ("br0", "lan_port53")


def test_a_clean_run_has_an_empty_reason_not_an_unknown_one(tmp_path):
    st, _ = host_stand(tmp_path)
    p = st.api.probe().plumbing
    assert (p.lan_if, p.lan_fail) == (LAN_IF, "")


def test_an_unread_result_of_the_run_is_unknown_not_a_clean_one(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_state", times=5)
    p = st.api.probe().plumbing
    assert (p.lan_if, p.lan_fail) == (None, None)


# ── подсети интерфейса маршрута по умолчанию ─────────────────────────────────
def test_the_probe_names_the_subnets_of_the_default_route_interface(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe().plumbing
    assert (p.lan_nets, p.lan_nets6) == ((LAN,), (LAN6,))
    assert {"dev": LAN_IF} in scene.calls("route.link_routes") and {"dev": LAN_IF} in scene.calls("route.link_routes6")
    assert scene.ops().count("route.default_route") == 1, "маршрут по умолчанию прочитан дважды за обход"


def test_an_unread_default_route_is_unknown_subnets(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("route.default_route", times=5)
    p = st.api.probe().plumbing
    assert (p.lan_nets, p.lan_nets6) == (None, None)


def test_no_default_route_is_no_ipv4_subnets_and_no_segment(tmp_path):
    scene = Scene()
    scene.route = DefaultRoute(present=False, dev=None, via=None)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe().plumbing
    assert (p.lan_nets, p.lan_nets6) == ((), None)


@pytest.mark.parametrize(("op", "want"), [("route.link_routes", (None, (LAN6,))),
                                          ("route.link_routes6", ((LAN,), None))])
def test_one_unread_family_is_unknown_only_for_itself(tmp_path, op, want):
    st, scene = host_stand(tmp_path)
    scene.fail(op)
    p = st.api.probe().plumbing
    assert (p.lan_nets, p.lan_nets6) == want


# ── штамп договора линка ─────────────────────────────────────────────────────
def test_the_contract_stamp_is_read_from_the_head_of_the_standing_link_conf(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe()
    assert p.plumbing.contract == "1"
    assert {"kind": "link"} in scene.calls("link.gw_link_get")
    assert LINK_PRIV not in repr(p), "ключ линка ушёл в обход"


def test_no_link_conf_is_an_empty_stamp(tmp_path):
    scene = Scene()
    scene.link_text = None
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.contract == ""


def test_an_unread_link_conf_is_an_unknown_stamp_and_the_probe_goes_on(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_link_get", times=5)
    p = st.api.probe()
    assert p.plumbing.contract is None
    assert p.plumbing.router == ROUTER and p.link.up, "отказ чтения конфига линка сорвал обход"


# ── чтение последнего такта ──────────────────────────────────────────────────
def test_the_facts_of_the_tick_are_read_back_without_the_host(tmp_path):
    st, scene = host_stand(tmp_path)
    st.api.observed(st.api.probe())
    before = len(scene.host.calls)
    p = st.api.plumbing()
    assert (p.lan_if, p.lan_fail, p.lan_nets, p.lan_nets6, p.contract) == (LAN_IF, "", (LAN,), (LAN6,), "1")
    assert len(scene.host.calls) == before, f"чтение последнего такта ходило к хосту: {scene.host.ops()[before:]}"


def test_before_the_first_tick_every_fact_is_unknown(tmp_path):
    st, _ = host_stand(tmp_path)
    p = st.api.plumbing()
    assert (p.lan_if, p.lan_fail, p.lan_nets, p.lan_nets6, p.contract) == (None, None, None, None, None)


def test_the_facts_survive_a_restart_of_the_agent(tmp_path):
    from ._make import restart
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock))
    again = restart(st, scene)
    assert again.api.plumbing().lan_nets == (LAN,) and again.api.plumbing().contract == "1"


# ── «линк жив» у пира линка ──────────────────────────────────────────────────
@pytest.mark.parametrize(("age", "limit", "alive"), [(100, 120, True), (200, 120, False), (290, None, True),
                                                     (310, None, False)])
def test_the_link_peer_is_alive_by_the_threshold_of_the_module(tmp_path, age, limit, alive):
    """Порог — настройка `app.gateway.handshake_max_age` этого модуля, то же правило, что `Link.alive` такта."""
    scene = Scene()
    scene.link_age(age)
    st, _ = host_stand(tmp_path, scene, settings=None if limit is None else {"app.gateway.handshake_max_age": limit})
    peer = st.api.link_peer()
    assert peer is not None and peer.alive is alive
    assert st.api.probe().link.alive is alive, "пир и такт судят «линк жив» по-разному"


def test_a_link_peer_without_a_handshake_is_not_alive(tmp_path):
    scene = Scene()
    scene.link_age(None)
    st, _ = host_stand(tmp_path, scene)
    peer = st.api.link_peer()
    assert peer is not None and peer.handshake is None and peer.alive is False


def test_a_changed_threshold_is_taken_at_the_next_call(tmp_path):
    scene = Scene()
    scene.link_age(200)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.link_peer().alive is True
    st.conf.change("app.gateway.handshake_max_age", 120)
    assert st.api.link_peer().alive is False

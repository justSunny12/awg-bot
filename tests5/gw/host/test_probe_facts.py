"""Обход и самолечение: несекретные факты стоящего конфига линка в `Plumbing` и политика аплинка без лишних чтений.

Цена ошибки: соседи, которым нужен отпечаток раздела `link` или хост сервера, читают секретный конфиг линка у службы
хоста на каждую сборку снимка — ключ линка ходит по проводу; отпечаток, посчитанный не тем правилом, что у снимка, —
сервер шлёт раздел заново при каждом снимке; шлюз без аплинка, опрашивающий службу хоста каждый такт ради «аплинка
нет», — 3–5 лишних вызовов раз в такт.
"""
from __future__ import annotations

import dataclasses

from awgbot.agent.gw.host.model import Stale
from awgbot.agent.wire.gwchan import prints
from awgbot.core.route.model import GwPolicy

from ._make import LINK_TEXT, NAME, SECRETS, SRV_IP, Scene, host_stand, make_probe, refusal


# ── факты стоящего конфига линка ────────────────────────────────────────────
def test_the_probe_names_the_link_print_and_the_endpoint_host_of_the_standing_conf(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe().plumbing
    assert p.link_print == prints.link_print(LINK_TEXT) and len(p.link_print) == prints.PRINT_LEN
    assert p.link_host == NAME
    assert [c for c in scene.calls("link.gw_link_get") if c["kind"] == "link"] == [{"kind": "link"}], \
        "конфиг линка за обход читается не один раз"
    assert all(s not in repr(p) for s in SECRETS), "ключ линка в несекретных фактах"


def test_the_print_follows_the_rule_of_the_snapshot_and_ignores_the_stamp(tmp_path):
    scene = Scene()
    scene.link_text = LINK_TEXT.replace("# awg-bot: контракт линка 1\n", "")
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe().plumbing
    assert p.link_print == prints.link_print(LINK_TEXT) and p.contract == ""


def test_an_address_endpoint_is_the_host(tmp_path):
    scene = Scene()
    scene.link_text = LINK_TEXT.replace(f"Endpoint = {NAME}:51821", f"Endpoint = {SRV_IP}:51821")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.link_host == SRV_IP


def test_without_a_link_conf_the_facts_are_empty_not_unknown(tmp_path):
    scene = Scene()
    scene.link_text = None
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe().plumbing
    assert (p.contract, p.link_print, p.link_host) == ("", "", "")


def test_an_unread_link_conf_leaves_the_facts_unknown(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_link_get", refusal("link.gw_link_get", "unavailable", "connect", ""), times=5)
    p = st.api.probe().plumbing
    assert (p.contract, p.link_print, p.link_host) == (None, None, None)


def test_the_facts_go_with_the_tick_and_are_unknown_before_it(tmp_path):
    st, _ = host_stand(tmp_path)
    before = st.api.plumbing()
    assert (before.link_print, before.link_host) == (None, None)
    st.api.observed(st.api.probe())
    after = st.api.plumbing()
    assert (after.link_print, after.link_host) == (prints.link_print(LINK_TEXT), NAME)


# ── политика аплинка ─────────────────────────────────────────────────────────
def test_after_a_tick_that_found_no_uplink_the_heal_asks_the_host_nothing(tmp_path):
    st, scene = host_stand(tmp_path, Scene(policy=GwPolicy(rule=False, route=False)))
    probe = make_probe(st.clock)
    st.api.observed(dataclasses.replace(probe, uplink=dataclasses.replace(probe.uplink, iface=None, rule=None,
                                                                            route=None)))
    before = len(scene.ops())
    got = st.api.heal(Stale())
    assert got.policy == ()
    assert scene.ops()[before:] == [], f"такт аплинка не нашёл, а лечение ходило к службе хоста: {scene.ops()[before:]}"


def test_before_any_tick_the_heal_reads_the_policy_live(tmp_path):
    scene = Scene(policy=GwPolicy(rule=False, route=True))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.heal(Stale())
    assert got.policy == ("rule",)
    assert "route.gw_policy" in scene.ops() and "route.gw_policy_put" in scene.ops()

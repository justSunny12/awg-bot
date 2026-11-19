"""Самопроверка обвязки стенда `gw.mon`: обстановка отвечает типами договоров соседей и пишет журнал по порядку,
шов выхода наружу и разброс ведут себя, как описано в `_make`.

Цена ошибки: тесты такта сверяют порядок, которого обвязка не записала, или «мёртвый выход», которого шов не
изображает, — проверяется подставка, а не монитор.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.channel.model import Traffic
from awgbot.agent.gw.host.model import Link, Probe
from awgbot.agent.gw.mon.model import Check
from tests5.kit import FakeClock

from ._make import ADMIN_TG, BOT, LINK_PEER, Net, Scene, Spread, chk, row


def test_the_probe_carries_the_link_the_checks_and_the_table_of_the_scene():
    scene = Scene(FakeClock())
    scene.rx, scene.tx = 10, 20
    p = scene.gwhost.probe()
    assert isinstance(p, Probe) and isinstance(p.link, Link)
    assert (p.link.rx, p.link.tx, p.link.alive, p.link.peer) == (10, 20, True, LINK_PEER)
    assert p.table is scene.table and p.checks == scene.checks


def test_a_dead_link_has_no_peer_and_an_unknown_one_no_handshake():
    scene = Scene(FakeClock())
    scene.link_state = "dead"
    dead = scene.gwhost.link()
    assert (dead.alive, dead.peer, dead.handshake) == (False, None, "stale")
    scene.link_state = "unknown"
    assert scene.gwhost.link().handshake == "unknown"
    scene.link_state, scene.peer_fresh = "alive", False
    assert scene.gwhost.link().peer is None, "адрес сервера без свежего рукопожатия"


def test_the_journal_keeps_the_order_of_calls_across_neighbours():
    scene = Scene(FakeClock())
    p = scene.gwhost.probe()
    scene.sshaccess.follow(table=p.table)
    scene.lan.observe(probe=p)
    scene.cfg.tick()
    assert scene.ops() == ["gw.host.probe", "gw.sshaccess.follow", "gw.lan.observe", "gw.cfg.tick"]
    assert scene.args_of("gw.sshaccess", "follow") == [{"table": p.table}]


def test_listeners_see_the_call_before_its_answer():
    scene = Scene(FakeClock())
    seen: list[dict] = []
    scene.listeners[("gw.keep", "tick")] = seen.append
    scene.keep.tick()
    assert seen == [{}]


def test_the_admin_binding_names_the_current_bot_and_the_adapter_switches_off():
    scene = Scene(FakeClock())
    admin = scene.identity.admin()
    assert admin.bindings[0].subject == ADMIN_TG and admin.bindings[0].seen_by == f"telegram:{BOT}"
    scene.bot_on = False
    assert scene.telegram.adapter().on is False


def test_channel_traffic_and_hardware_follow_the_scene():
    scene = Scene(FakeClock())
    scene.ch_rx, scene.ch_tx = 5, 7
    assert scene.channel.traffic() == Traffic(rx=5, tx=7)
    scene.missing = ("6.12.1-DUMMY",)
    hw = scene.health.hardware()
    assert (hw.kernels_missing, hw.missing_names) == (1, ("6.12.1-DUMMY",))


def test_the_net_answers_by_target_and_fails_with_oserror():
    net = Net()
    net("192.0.2.1", 53, 3)
    net.ok = False
    with pytest.raises(OSError):
        net("192.0.2.1", 53, 3)
    net.answers["198.51.100.1"] = True
    net("198.51.100.1", 53, 3)
    assert net.calls[0] == ("192.0.2.1", 53, 3.0)
    assert net.rounds() == 2, "повтор цели — следующая проба, другая цель — та же проба"


def test_the_spread_takes_its_share_of_the_jitter_segment():
    s = Spread(0.25)
    assert s(100.0) == 80.0 and s.calls == [100.0]
    assert Spread(0.0)(100.0) == 60.0 and Spread(1.0)(100.0) == 140.0


def test_snapshots_read_what_was_put():
    from awgbot.agent.wire.gwchan.snapshot import Snapshot
    scene = Scene(FakeClock())
    snap = Snapshot(bundle=None, link_contract=None, mark_status="confirmed", agent_version=None, awg_generation=None,
                    adapters=(), cfg=None, peer_nets=None, egress_ok=True, lan_addr="", boot_id=None, ts=None,
                    rev=None, rsv=None, quo=None, attn=None, srv_ep=None)
    assert scene.channel.snapshot_put(snapshot=snap) is True
    assert scene.snapshots() == [snap]


def test_chk_and_row_build_contract_values():
    c = chk("transit", None, "lan", heal=True)
    assert isinstance(c, Check) and (c.group, c.ok, c.heal) == ("lan", None, True)
    r = row("evt_gateway_link_down", "calm", {"rf_down": True})
    assert (r.kind, r.variant, r.fields, r.to.role) == ("evt_gateway_link_down", "calm", {"rf_down": True}, "admin")

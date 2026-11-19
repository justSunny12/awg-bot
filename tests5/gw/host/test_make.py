"""Самопроверка обвязки стенда `gw.host`: подставной шлюз отвечает по договорам службы хоста и держит своё состояние.

Цена ошибки: подставной хост, который «откатывает» сам или отвечает не тем типом, делает зелёными тесты транзакций,
которые на настоящем хосте оставили бы шлюз без линка; заглушки ключей, похожие на настоящие, остановят выпуск.
"""
from __future__ import annotations

import os

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.core.iface import api as iface_api
from awgbot.core.job import api as job_api
from awgbot.core.link import api as link_api
from awgbot.core.link.model import GwEnv, UplinkKeys
from awgbot.core.net import api as net_api
from awgbot.core.unit import api as unit_api

from ._make import (CLIENT, ENV, LINK_IF, LINK_KA, LINK_MOVED, LINK_TEXT, NEW_PUB, UNIT, UPLINK_IF, UPLINK_NEW,
                    UPLINK_PUB, UPLINK_TEXT, Killed, Scene, key, ran, refusal)


def _link(scene: Scene):
    return scene.host.of("link", link_api.Api)


def test_sample_keys_are_built_in_code_and_confs_pass_the_wire_form():
    assert key(0x11) != key(0x22) and len(key(0x11)) == 44
    for text, kind in ((LINK_TEXT, "link"), (LINK_KA, "link"), (LINK_MOVED, "link"), (UPLINK_TEXT, "uplink"),
                       (UPLINK_NEW, "uplink")):
        assert wgconf.from_lines(wgconf.to_lines(text, kind)) == text
    assert set(ENV) == {"CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                        "LINK_CHANNEL_PORT"}


def test_env_put_reports_the_previous_values_and_the_rollback_restores_them():
    scene = Scene()
    link = _link(scene)
    got = link.gw_env_put(GwEnv(admin_ips=("198.51.100.70",)))
    assert got.changed and got.prev.admin_ips == ("198.51.100.66",)
    link.gw_env_put(got.prev)
    assert scene.env.admin_ips == ("198.51.100.66",) and scene.env.client_subnet == CLIENT


def test_the_link_script_names_how_and_a_restart_gives_a_handshake_only_after_time_passes():
    scene = Scene(link_how="restarted")
    scene.link_age(600)
    link, iface = _link(scene), scene.host.of("iface", iface_api.Api)
    assert link.gw_link_apply(wgconf.to_lines(LINK_TEXT, "link"), ()).how == "unchanged"
    before = scene.link_hs
    assert link.gw_link_apply(wgconf.to_lines(LINK_MOVED, "link"), ()).how == "restarted"
    assert iface.handshake(LINK_IF).at == before, "рукопожатие появилось без хода времени"
    scene.sleep(5)
    assert iface.handshake(LINK_IF).at == scene.epoch()
    scene.link_after = "none"
    scene.link_age(600)
    link.gw_link_apply(wgconf.to_lines(LINK_TEXT, "link"), ())
    scene.sleep(90)
    assert iface.show(LINK_IF)[0].handshake == scene.epoch() - 690


def test_failures_and_hooks_are_consumed_in_order():
    scene = Scene()
    seen: list[str] = []
    scene.fail("link.gw_env", times=1).on("link.gw_env", lambda: seen.append("hook"))
    link = _link(scene)
    with pytest.raises(HostRefused) as e:
        link.gw_env()
    assert e.value.refusal.op == "link.gw_env" and seen == ["hook"]
    assert link.gw_env().link_if == LINK_IF
    scene.fail("link.gw_reassert", Killed())
    with pytest.raises(Killed):
        link.gw_reassert()


def test_the_uplink_transaction_keeps_a_copy_until_end_and_revert_restores_keys():
    scene = Scene()
    link = _link(scene)
    out = link.gw_uplink_begin(wgconf.to_lines(UPLINK_NEW, "uplink"), UPLINK_IF, UplinkKeys(pub=NEW_PUB, prev_pub=UPLINK_PUB), 20)
    assert out.how == "installed" and scene.lock_held and scene.env.gateway_pubkey == NEW_PUB
    back = link.gw_uplink_end(UPLINK_IF, False, UplinkKeys(pub=UPLINK_PUB, prev_pub=None))
    assert back.how == "reverted" and scene.uplink == UPLINK_TEXT and scene.env.gateway_pubkey == UPLINK_PUB
    assert not scene.lock_held
    scene.begins.append(ran("refused", why="conf_rejected"))
    assert link.gw_uplink_begin(wgconf.to_lines(UPLINK_NEW, "uplink"), UPLINK_IF,
                                UplinkKeys(pub=NEW_PUB, prev_pub=None), 20).why == "conf_rejected"
    assert scene.uplink == UPLINK_TEXT


def test_unit_state_follows_the_sequence_and_silence_is_empty_fields():
    scene = Scene(unit_seq=["activating", ""])
    unit = scene.host.of("unit", unit_api.Api)
    assert unit.state(UNIT).active == "activating"
    assert unit.state(UNIT).active == ""
    assert unit.state(UNIT).active == "active"


def test_the_join_job_runs_for_its_polls_and_moves_the_clock():
    scene = Scene(job_polls=2)
    job = scene.host.of("job", job_api.Api)
    start = scene.epoch()
    assert job.wait("0123456789abcdef", 50).ran is None
    assert job.wait("0123456789abcdef", 50).ran is None
    assert job.wait("0123456789abcdef", 50).ran.how == "done"
    assert scene.epoch() - start == 100


def test_the_uplink_dns_socket_is_a_real_descriptor_handed_over():
    scene = Scene()
    fd = scene.host.of("net", net_api.Api).socket("uplink_dns", iface=UPLINK_IF)
    assert isinstance(fd, int) and fd >= 0
    os.close(fd)


def test_refusal_helper_is_a_host_refusal_of_the_named_op():
    e = refusal("fw.gw_table", "failed", "timeout")
    assert (e.refusal.op, e.refusal.code, e.refusal.why) == ("fw.gw_table", "failed", "timeout")

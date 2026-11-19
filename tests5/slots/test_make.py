"""Самопроверка общего стенда слотов (`_make.py`) в той части, что не требует тела модуля: подставной шлюз над
настоящим проводом, подставная служба хоста, нижние вне области людей, порты верхних и их общий журнал, вход
программы переноса.

Цена ошибки: подставной шлюз подписывает слова не тем ключом или не тем нонсом — тесты канала падают на
стенде, а не на модуле, или, хуже, проходят на словах, которые настоящий шлюз не пошлёт; исходы службы хоста не
по договору `core/**` — тело слотов проверяется на ответах, которых служба хоста не даёт; журнал портов теряет
порядок и тест «трафик увели до снятия линка» проходит всегда.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.core.link import api as link_api
from awgbot.core.link.model import SlotLink
from awgbot.core.route import api as route_api
from awgbot.core.update import api as update_api
from awgbot.proto.errors import ApiError
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import IfName, Net4, Port
from tests5.kit import FakeClock

from ._make import (FIRST_LINK, Core, Gw, Late, Lower, Trail, Upper, key, link_name, link_of, sides,
                    transfer_line)


def _server_first(gw: Gw, kind: str, body: dict, srv_nonce: bytes = b"\x09" * 16) -> bytes:
    """Первое слово сервера так, как его подпишет сервер: нонсом шлюза, со своим нонсом в теле."""
    full = {**body, "nonce": envelope.nonce_b64(srv_nonce)}
    return envelope.pack(gw.key, kind, kinds.build(kind, full), now=1_700_000_000, seq=0, nonce=gw.nonce)


ROLE = {"active": True, "standby": False, "name": "srv-one", "lan_virtual": [], "server": VERSION, "line": LINE,
        "adapters": []}


# ── подставной шлюз ──────────────────────────────────────────────────────────

def test_the_gateway_hello_is_signed_by_the_channel_key_without_a_nonce():
    gw = Gw(1, FakeClock())
    raw = envelope.unpack(envelope.channel_key(gw.priv), gw.hello())
    assert kinds.first("gateway", raw) == kinds.First("hello", VERSION, LINE)
    assert raw["nonce"] == envelope.nonce_b64(gw.nonce) and raw["seq"] == 0
    assert kinds.parse("gateway", raw).kind == "hello"


def test_the_channel_key_is_the_one_of_the_gateway_side_the_server_reads():
    """Ключ канала сервер выводит из закрытого ключа шлюзовой стороны (`link.slot_side`)."""
    gw = Gw(2, FakeClock())
    conf = gw.side_conf("10.99.99.4/30", 8443)
    priv = next(line.value for line in conf.lines if line.key == "PrivateKey")
    assert envelope.channel_key(priv) == gw.key
    assert {line.key for line in conf.lines} >= {"PrivateKey", "Address", "PublicKey", "Endpoint"}


def test_a_hello_of_another_line_keeps_the_constant_part():
    gw = Gw(1, FakeClock())
    raw = envelope.unpack(gw.key, gw.hello_other("6.0.0"))
    assert kinds.first("gateway", raw) == kinds.First("hello", "6.0.0", "6.0.0")


def test_the_42_hello_is_a_foreign_form():
    gw = Gw(1, FakeClock())
    raw = envelope.unpack(gw.key, gw.hello_42())
    assert kinds.first("gateway", raw) is None, "hello 4.2.0 стенда прочитан как форма 5.x"
    assert "line" not in raw and "caps" in raw


def test_the_gateway_takes_the_server_role_and_signs_on_with_the_server_nonce():
    gw = Gw(1, FakeClock())
    gw.hello()
    msg = gw.take(_server_first(gw, "role", ROLE))
    assert msg.kind == "role" and gw.first == kinds.First("role", VERSION, LINE)
    assert gw.server_nonce == b"\x09" * 16
    line = gw.snap(egress_ok=True)
    raw = envelope.unpack(gw.key, line, nonce=gw.server_nonce)
    assert raw["t"] == "snap" and raw["seq"] == 1 and raw["agent_version"] == VERSION
    with pytest.raises(envelope.EnvelopeError):
        envelope.unpack(gw.key, line)                    # без нонса сервера подпись не сходится


def test_the_gateway_takes_need_release():
    gw = Gw(1, FakeClock(), line="6.0.0", agent="6.0.0")
    gw.hello()
    msg = gw.take(_server_first(gw, "need_release", {"need": VERSION, "line": LINE}))
    assert msg.kind == "need_release" and gw.first.line == LINE


def test_the_gateway_refuses_a_replayed_server_word():
    gw = Gw(1, FakeClock())
    gw.hello()
    first = _server_first(gw, "role", ROLE)
    gw.take(first)
    with pytest.raises(envelope.EnvelopeError):
        gw.take(first)


def test_the_gateway_refuses_a_foreign_server_first_word():
    gw = Gw(1, FakeClock())
    bad = envelope.pack(gw.key, "role", {"active": True}, now=1, seq=0, nonce=gw.nonce)
    with pytest.raises(AssertionError):
        gw.take(bad)


def test_the_join_hello_carries_the_join_and_the_ephemeral_key():
    gw = Gw(3, FakeClock(), priv=key(0x77))
    raw = envelope.unpack(gw.key, gw.join_hello("0123456789abcdef"))
    msg = kinds.parse("gateway", raw)
    assert (msg.body["join"], msg.body["host"]) == ("0123456789abcdef", "gw-host")
    assert envelope.unb64u(str(msg.body["eph"])) == gw.eph_pub


def test_both_ends_compute_the_same_code():
    from awgbot.agent.wire import sas
    gw = Gw(3, FakeClock())
    srv_priv, srv_pub = sas.new_pair()
    mine = gw.sas_code(envelope.b64u(srv_pub), "0123456789abcdef", 3)
    theirs = sas.code("0123456789abcdef", 3, gw.eph_pub, srv_pub, sas.shared(srv_priv, gw.eph_pub))
    assert mine == theirs and len(mine) == sas.LENGTH


def test_gateway_words_follow_the_clock():
    clock = FakeClock()
    gw = Gw(1, clock)
    clock.shift(minutes=5)
    raw = envelope.unpack(gw.key, gw.hello())
    assert raw["ts"] == int(clock.now().timestamp())


# ── служба хоста ─────────────────────────────────────────────────────────────

def _core():
    trail, low = Trail(), Lower()
    gws = {1: Gw(1, FakeClock())}
    return Core(trail, low, gws, {1: link_of(1)}), trail, low, gws


def _link(n: int = 1) -> SlotLink:
    name, port, cidr = link_of(n)
    return SlotLink(iface=IfName(name), port=Port(port), net=Net4(cidr))


def test_the_host_defaults_are_by_the_core_contracts():
    """Исходы по умолчанию проходят кодек ответа договоров `core.link`, `core.route`, `core.update`."""
    core, trail, _, _ = _core()
    link = core.host.of("link", link_api.Api)
    assert link.slot_reset(_link()).end == "ok"
    assert link.slot_join(_link(), "stage", join="0123456789abcdef").how == "staged"
    assert link.slot_rekey(_link(), "commit").how == "committed"
    assert link.slot_ping(IfName(FIRST_LINK)).ms == 12
    assert core.host.of("update", update_api.Api).state().busy is False
    assert core.host.of("route", route_api.Api).lanmap_present() is True
    assert trail.names("core") == ["link.slot_reset", "link.slot_join", "link.slot_rekey", "link.slot_ping",
                                   "update.state", "route.lanmap_present"]


def test_the_gateway_side_of_a_link_comes_from_its_gateway():
    core, _, _, gws = _core()
    conf = core.host.of("link", link_api.Api).slot_side(IfName(FIRST_LINK))
    assert next(x.value for x in conf.lines if x.key == "PrivateKey") == gws[1].priv
    with pytest.raises(HostRefused):
        core.host.of("link", link_api.Api).slot_side(IfName("awglink9"))


def test_a_rollback_takes_the_link_config_off_the_host():
    core, _, low, _ = _core()
    low.head(*link_of(1))
    core.host.of("link", link_api.Api).slot_rollback(_link())
    assert low.heads == []


def test_a_refused_step_is_journaled_and_heals():
    core, trail, _, _ = _core()
    core.refuse("link.slot_reset", "busy", why="lock")
    with pytest.raises(HostRefused) as e:
        core.host.of("link", link_api.Api).slot_reset(_link())
    assert (e.value.refusal.code, e.value.refusal.why) == ("busy", "lock")
    core.heal("link.slot_reset")
    assert core.host.of("link", link_api.Api).slot_reset(_link()).end == "ok"
    assert trail.names() == ["link.slot_reset", "link.slot_reset"]


# ── нижние и верхние ─────────────────────────────────────────────────────────

def test_the_lower_fakes_answer_by_their_contracts():
    low = Lower()
    low.head(*link_of(2))
    assert [h.name for h in low.peers.heads()] == [link_name(2)]
    assert low.peers.live_addrs(IfName(link_name(2))) == ["10.99.99.5/30"]
    assert low.configs.own_host() == "203.0.113.10" and low.configs.keepalive() == "25"
    assert low.mail.secret() is None and low.telegram.adapter().on is True
    assert low.health.boot().id == "boot-1" and low.resolver.admin().serving is True


def test_the_upper_ports_share_one_ordered_journal():
    trail = Trail()
    up = Upper(trail)
    up.traffic.release(2)
    up.policy.put(m.SlotRoute(slot=2, link=IfName(link_name(2))))
    up.rider("quorum").closed(2)
    assert trail.names() == ["traffic.release", "policy.put", "rider.quorum.closed"]
    assert trail.index("policy.put") == 1
    with pytest.raises(AssertionError):
        trail.index("filter.refresh")


def test_the_upper_answers_and_fails_by_the_test():
    up = Upper(Trail())
    assert up.releases.for_join() == m.JoinRelease(version=VERSION, kit=False)
    up.set("traffic.active", 1)
    assert up.traffic.active() == 1
    up.fail("traffic.release", ApiError("failed", {"why": "DUMMY"}))
    with pytest.raises(ApiError):
        up.traffic.release(1)


def test_without_the_transitional_package_the_foreign_ports_are_empty():
    up = Upper(Trail())
    assert (up.foreign_hello, up.foreign_update) == (None, None)
    assert [r.family for r in up.riders] == ["upd", "quorum", "restore"]
    up = Upper(Trail(), foreign=True)
    assert [r.family for r in up.riders] == ["upd", "quorum", "restore", "u42"]
    assert up.foreign_update.can(2) is True and up.foreign_hello.take(2, {}, object()) is False
    assert len(up.sessions) == 1


def test_the_rider_stub_is_a_rider():
    up = Upper(Trail())
    rider: slots_api.Rider = up.rider("upd")
    assert rider.opened(1, VERSION) == []


def test_late_reserved_is_empty_until_the_slots_are_built():
    late = Late()
    assert late() == set()
    late.target = lambda: ["192.0.2.9"]
    assert late() == {"192.0.2.9"}


# ── вход программы переноса и линки ──────────────────────────────────────────

def test_the_transfer_line_is_the_form_of_the_transfer_program():
    """`{version, line, need, gateway, since, told}`: у чужой формы линии нет, событие не положено."""
    v = transfer_line()
    assert set(v) == {"version", "line", "need", "gateway", "since", "told"}
    assert (v["version"], v["line"], v["need"], v["gateway"], v["told"]) == ("4.2.0", None, VERSION, True, False)


def test_links_follow_the_default_settings():
    assert link_of(1) == (FIRST_LINK, 443, "10.99.99.0/30")
    assert link_of(2) == (FIRST_LINK + "2", 8443, "10.99.99.4/30")
    assert sides("10.99.99.4/30") == ("10.99.99.5", "10.99.99.6")
    assert m.GW_INTERFACE.key == "app.routing.gw_interface"

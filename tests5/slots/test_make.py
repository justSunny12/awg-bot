"""Самопроверка общего стенда слотов (`_make.py`) в той части, что не требует тела модуля: подставной шлюз над
настоящим проводом, подставная служба хоста, нижние вне области людей, порты верхних и их общий журнал, вход
программы переноса.

Цена ошибки: подставной шлюз подписывает слова не тем ключом или не тем нонсом — тесты канала падают на
стенде, а не на модуле, или, хуже, проходят на словах, которые настоящий шлюз не пошлёт; исходы службы хоста не
по договору `core/**` — тело слотов проверяется на ответах, которых служба хоста не даёт; журнал портов теряет
порядок и тест «трафик увели до снятия линка» проходит всегда.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.core.link import api as link_api
from awgbot.core.link.model import Conf, ConfLine, SlotLink
from awgbot.core.route import api as route_api
from awgbot.core.update import api as update_api
from awgbot.proto.errors import ApiError
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import IfName, Net4, Port
from tests5.kit import FakeClock

from ._make import (FIRST_LINK, OBF, Clock, Core, Dial, Gw, Gws, Late, Lower, Slots, Trail, Upper, again, fresh,
                    key, link_name, link_of, raw_word, sides, transfer_line)
from ._pipe import Pipe, wait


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


def test_links_follow_the_settings_of_the_stand():
    """Подсеть и порт линка слота — из настроек стенда (как их видит модуль), а не только из умолчаний."""
    s = {"app.routing.link_cidrs": ["127.0.0.0/30", "127.0.0.4/30"], "app.routing.link_ports": [7001, 7002]}
    assert link_of(2, s) == (FIRST_LINK + "2", 7002, "127.0.0.4/30")
    assert link_of(3, s)[2] == "10.99.99.8/30"


# ── шлюзовая сторона и новые сессии ──────────────────────────────────────────

def test_the_gateway_side_has_the_obfuscation_and_no_key_outside_the_link_whitelist():
    conf = Gw(1, FakeClock()).side_conf("10.99.99.0/30", 443)
    names = [x.key for x in conf.lines if x.section == "Interface"]
    assert "Table" not in names, "Table вне белого списка вида link — служба хоста такой строки не отдаст"
    assert [k for k, _ in OBF] == [n for n in names if n not in ("PrivateKey", "Address")]

    class Own(Gw):
        def side_conf(self, cidr, port):
            base = super().side_conf(cidr, port)
            extra = ConfLine(section="Interface", index=0, key="Jc", value="9")
            return Conf(kind=base.kind, lines=base.lines + (extra,), stamp=base.stamp)
    jc = [x for x in Own(1, FakeClock()).side_conf("10.99.99.0/30", 443).lines if x.key == "Jc"]
    assert [x.value for x in jc] == ["9"], "наследник со своей стороной получил двойную обфускацию"


def test_again_keeps_the_key_and_the_nonce_and_fresh_gives_its_own_nonce():
    gw = Gw(2, FakeClock())
    gw.hello()
    same = again(gw)
    assert (same.key, same.nonce, same.seq, same.server_nonce) == (gw.key, gw.nonce, -1, b"")
    first = gw.nonce
    fresh(gw)
    second = gw.nonce
    assert second != first and gw.seq == -1 and gw.first is None
    fresh(gw)
    assert gw.nonce not in (first, second) and len(gw.nonce) == envelope.NONCE_BYTES


def test_raw_word_is_signed_as_asked():
    gw = Gw(1, FakeClock())
    gw.server_nonce = b"\x05" * envelope.NONCE_BYTES
    raw = envelope.unpack(gw.key, raw_word(gw, "zz_later", {"x": 1}), nonce=gw.server_nonce)
    assert (raw["t"], raw["x"]) == ("zz_later", 1)


# ── транспорт канала в памяти ────────────────────────────────────────────────

class _Toy:
    """Игрушечный сервер одного соединения транспорта в памяти: на каждую строку — `answer(line)` строк ответа."""

    def __init__(self, pipe, answer, *, addr="10.99.99.1", port=8787, first_s=None):
        self.lis = pipe.listen(addr, port)
        self.answer, self.first_s = answer, first_s
        self.got: list = []
        self.timeouts = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn = None
        while conn is None:
            conn = self.lis.accept(1.0)
        while True:
            line = conn.readline(1000, self.first_s)
            if line is None:
                self.timeouts += 1
                conn.close()
                return
            if not line:
                return
            self.got.append((conn.local, conn.peer, line))
            for out in self.answer(line):
                conn.write(out, 1.0)


def test_a_connection_reaches_the_listener_with_its_addresses_and_answers_come_back():
    pipe = Pipe(FakeClock())
    toy = _Toy(pipe, lambda line: [b"one\n", b"two\n"])
    end = pipe.dial("10.99.99.1", 8787, "10.99.99.2")
    end.send(b"hello\n")
    assert end.read() == [b"one\n", b"two\n"], "ответы сервера не пришли к моменту, когда он разобрал присланное"
    assert toy.got == [("10.99.99.1", "10.99.99.2", b"hello\n")]
    assert end.recv() is None, "сервер разобрал всё и молчит — строки нет"
    with pytest.raises(AssertionError):
        end.line()
    end.close()
    assert wait(lambda: not toy.thread.is_alive()), "сервер не увидел конца соединения"


def test_no_listener_is_a_failure_and_a_down_address_does_not_listen():
    pipe = Pipe(FakeClock())
    with pytest.raises(AssertionError):
        pipe.dial("10.99.99.1", 8787, "10.99.99.2", timeout=0.05)
    pipe.down("10.99.99.5")
    with pytest.raises(OSError):
        pipe.listen("10.99.99.5", 8787)
    pipe.up("10.99.99.5")
    assert pipe.listen("10.99.99.5", 8787) is not None and pipe.listening("10.99.99.5", 8787)


def test_the_first_line_waits_by_the_stand_clock_and_closes_after_its_term():
    clock = Clock()
    pipe = Pipe(clock)
    clock.watchers.append(pipe.tick)
    toy = _Toy(pipe, lambda line: [], first_s=15)
    end = pipe.dial("10.99.99.1", 8787, "10.99.99.2")
    assert wait(end.idle), "сервер не стал ждать первую строку"
    clock.shift(seconds=14)
    assert wait(end.idle) and not end.closed, "срок истёк раньше, чем по часам стенда"
    clock.shift(seconds=2)
    assert end.line() == b"" and toy.timeouts == 1, "срок по часам стенда не закрыл соединение"


def test_closing_the_listener_drops_the_connections_it_did_not_take():
    pipe = Pipe(FakeClock())
    lis = pipe.listen("10.99.99.1", 8787)
    end = pipe.dial("10.99.99.1", 8787, "10.99.99.2")
    lis.close()
    assert end.closed and not pipe.listening("10.99.99.1", 8787)
    assert end.send(b"x\n") is False


def test_a_line_over_the_limit_is_too_long():
    from awgbot.agent.slots.channel.transport import TooLong
    pipe = Pipe(FakeClock())
    lis = pipe.listen("10.99.99.1", 8787)
    end = pipe.dial("10.99.99.1", 8787, "10.99.99.2")
    conn = lis.accept(1.0)
    end.send(b"A" * 50 + b"\n")
    with pytest.raises(TooLong):
        conn.readline(10, None)


# ── стенд: умолчания нижних, шлюзы, сборка ──────────────────────────────────

def test_the_lower_defaults_go_only_to_unprogrammed_operations():
    low = Lower()
    mine = object()
    low.resolver.answer_with("users", lambda: mine)
    low.defaults()
    assert low.resolver.users() is mine, "умолчание встало в очередь перед ответом стенда-наследника"
    assert low.configs.of_gateway(7).device == 7
    assert [o.key for o in low.peers.params(IfName("awg0")).opts] == [k for k, _ in OBF]


def test_a_gateway_put_into_the_stand_gets_a_transport():
    class Stand:
        pass
    gws = Gws(Stand())                                 # type: ignore[arg-type]
    gws[1] = Gw(1, FakeClock())
    assert isinstance(gws[1].transport, Dial) and gws[1].transport.slot == 1
    own = Gw(2, FakeClock())
    own.transport = "mine"
    gws[2] = own
    assert gws[2].transport == "mine"


def test_the_stand_dials_its_listener_and_a_portion_swap_of_build_slots_changes_nothing(tmp_path, monkeypatch):
    from . import _make as common

    def broken(w):
        raise AssertionError("сборка стенда пошла через подменённый build_slots")
    monkeypatch.setattr(common, "build_slots", broken)
    w = Slots(tmp_path)
    gw = w.usable_slot(1)
    end = gw.transport.connect()
    end.send(gw.hello())
    assert [gw.take(x).kind for x in end.read()] == ["role"]
    w.close()


def test_a_slot_added_while_listening_gets_its_listener_and_a_restart_keeps_the_base(tmp_path):
    w = Slots(tmp_path)
    w.usable_slot(1)
    w.listen()
    w.usable_slot(2)
    assert w.pipe.wait_listening(w.srv_side(2), w.port), "слушатель не встал на адрес слота, заведённого позже"
    new = w.restart()
    assert [s.id for s in new.slots.list()] == [1, 2] and new.gws is w.gws and new.gws.stand is new
    conn, first = new.session(1, again(new.gws[1]))
    assert first.kind == "role"
    assert not any(r.thread.is_alive() for r in w.__dict__.get("_runners", [])), "прежний «процесс» слушает"
    new.close()

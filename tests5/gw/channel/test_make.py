"""Самопроверка стенда канала: транспорт в памяти и подставной сервер говорят настоящим проводом, а подставные
соседи отвечают типами договора. Без этого тесты модуля проверяли бы выдумку стенда.

Здесь второй конец — игрушечный шлюз из функций провода (тела модуля нет): он делает то, что обещает договор
провода, и подставной сервер обязан его понять.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.gw.channel.model import Server
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds, relay
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock
from tests5.wire.gwchan import _make as words

from ._make import CONF, LINK_ADDR, PRIV, SERVER_ADDR, Scene, snap
from ._pipe import Net, wait
from ._srv import SERVER_NONCE, Srv

GW_NONCE = b"\x07" * envelope.NONCE_BYTES


class ToyGw:
    """Игрушечный шлюз: первое слово без нонса со своим нонсом, дальше — нонсом сервера."""

    def __init__(self, conn, clock):
        self.conn, self.clock = conn, clock
        self.key = envelope.channel_key(PRIV)
        self.seq = -1
        self.srv_nonce = b""
        self.last = None

    def send(self, kind, body, first=False):
        self.seq += 1
        built = kinds.build(kind, body)
        line = envelope.pack(self.key, kind, built, now=self.clock.now().timestamp(), seq=self.seq,
                             pad=kinds.WORDS[kind].pad, nonce=b"" if first else self.srv_nonce)
        assert self.conn.write(line, 30)

    def recv(self, timeout=15):
        line = self.conn.readline(envelope.MAX_LINE, timeout)
        if not line:
            return line
        raw = envelope.unpack(self.key, line, last_seq=self.last, nonce=GW_NONCE)
        self.last = raw["seq"]
        if raw.get("nonce"):
            self.srv_nonce = envelope.nonce_from(raw["nonce"])
        return kinds.parse("server", raw)


def _pair():
    clock = FakeClock()
    net = Net(clock)
    gw = ToyGw(net.connect(SERVER_ADDR, 8787, 5), clock)
    srv = Srv(net.accept(), PRIV, clock)
    return clock, net, gw, srv


def test_the_server_reads_the_hello_and_its_nonce():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "agent": VERSION, "line": LINE,
                      "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    msg = srv.hello()
    assert msg.kind == "hello" and srv.first.version == VERSION and srv.first.line == LINE
    assert srv.gw_nonce == GW_NONCE
    assert net.dials == [(SERVER_ADDR, 8787, 0.0)]


def test_the_role_goes_signed_with_the_gateway_nonce_and_the_answer_with_the_server_nonce():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    srv.hello()
    srv.role(name="gw-one", lan_virtual=["10.200.3.0/24"])
    role = gw.recv()
    assert role.kind == "role" and role.body["name"] == "gw-one" and gw.srv_nonce == SERVER_NONCE
    gw.send("cfg_ack", words.body("cfg_ack"))
    assert srv.take().kind == "cfg_ack"


def test_a_word_signed_with_a_wrong_nonce_is_not_taken_by_the_server():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    srv.hello()
    gw.send("installed", {})                     # нонса сервера шлюз ещё не знает — подпись без него
    with pytest.raises(envelope.EnvelopeError):
        srv.take()


def test_the_drain_stops_at_the_mark():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    srv.hello()
    srv.role()
    gw.recv()
    gw.send("cfg_ack", words.body("cfg_ack"))
    gw.send("installed", {})
    assert [m.kind for m in srv.drain()] == ["cfg_ack"]


def test_the_gateway_read_times_out_by_the_fake_clock():
    clock, net, gw, srv = _pair()
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(gw.conn.readline(1024, 15)))
    t.start()
    assert wait(srv.peer.idle), "читатель шлюза не встал в ожидание"
    clock.shift(seconds=16)
    net.tick()
    t.join(5)
    assert got == [None], got


def test_closing_is_seen_by_both_ends():
    clock, net, gw, srv = _pair()
    srv.peer.close()
    assert gw.conn.readline(1024, 15) == b""
    assert gw.conn.write(b"x\n", 30) is False
    clock2, net2, gw2, srv2 = _pair()
    gw2.conn.close()
    assert srv2.peer.wait_closed(1.0) and srv2.peer.gw_closed and srv2.peer.line() == b""


def test_a_refused_dial_is_an_os_error_and_is_counted():
    net = Net(FakeClock())
    net.refuse(2)
    for _ in range(2):
        with pytest.raises(OSError):
            net.connect(SERVER_ADDR, 8787, 5)
    net.connect(SERVER_ADDR, 8787, 5)
    assert net.count() == 3


def test_relay_parts_assemble_what_the_wire_split():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    srv.hello()
    srv.role()
    gw.recv()
    blob = b"AWGBK1" + b"\x5a" * (relay.PART + 100)
    for part in relay.split(blob, "copy.enc"):
        gw.send("rst_part", part)
    asm, parts = srv.relay_parts()
    assert asm.blob() == blob and len(parts) == 2


def test_the_foreign_first_word_is_what_unpack_gives():
    clock, net, gw, srv = _pair()
    gw.send("hello", {**words.body("hello"), "nonce": envelope.nonce_b64(GW_NONCE)}, first=True)
    srv.hello()
    line, raw = srv.raw_first({"active": True, "name": "old"})
    assert kinds.first("server", raw) is None, "слово стенда «чужой формы» оказалось формой 5.x"
    assert raw["t"] == "role" and raw["name"] == "old"


def test_the_scene_answers_by_the_contract_types():
    sc = Scene(FakeClock())
    assert sc.host.link().addr == LINK_ADDR and sc.host.link().alive
    assert sc.host.link_conf().conf == CONF
    assert sc.host.env().channel_port is None
    sc.conf = None
    assert sc.host.link_conf() is None and sc.host.link().up is False
    assert sc.updates.alive(reason="channel") is True


def test_a_scene_part_logs_its_words_and_its_session():
    sc = Scene(FakeClock())
    p = sc.part("gw.cfg", ["cfg"], urgent=(), hello={"keep_hash": ""})
    p.words()["cfg"]({"gen": 1})
    server = Server(role="active", carries=True, standby=False, slot_name="gw-one", version=VERSION, bot="",
                    bot_name="", lan_virtual=())
    p.opened(server)
    p.closed()
    assert sc.entries() == [("word", "gw.cfg", "cfg", {"gen": 1}), ("opened", "gw.cfg", server), ("closed", "gw.cfg")]
    assert p.name() == "gw.cfg" and p.port() is None and p.urgent() == frozenset() and p.hello() == {"keep_hash": ""}


def test_the_snapshot_helper_gives_the_contract_type():
    s = snap(egress_ok=False)
    assert s.egress_ok is False and s.agent_version == "5.0.0"


def test_the_waiter_ends_by_the_fake_clock_or_by_the_event():
    from ._make import Waiter
    clock = FakeClock()
    w = Waiter(clock)
    ev = threading.Event()
    got: list[bool] = []
    t = threading.Thread(target=lambda: got.append(w(ev, 10)))
    t.start()
    assert w.wait_asked(1) and w.asked == [10.0]
    clock.shift(seconds=11)
    w.tick()
    t.join(5)
    assert got == [False]
    t2 = threading.Thread(target=lambda: got.append(w(ev, 10)))
    t2.start()
    assert w.wait_asked(2)
    ev.set()
    t2.join(5)
    assert got == [False, True] and w.waiting == 0


def test_a_held_peer_lets_the_gateway_write_only_so_many_lines_until_the_end():
    clock, net, gw, srv = _pair()
    srv.peer.hold(1)
    assert gw.conn.write(b"one\n", 30) is True
    got: list[bool] = []
    t = threading.Thread(target=lambda: got.append(gw.conn.write(b"two\n", 30)))
    t.start()
    assert srv.peer.line() == b"one\n"
    assert not srv.peer.has_line() and t.is_alive()
    srv.peer.close()
    t.join(5)
    assert got == [False]

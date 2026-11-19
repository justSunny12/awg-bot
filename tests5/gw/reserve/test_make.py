"""Самопроверка обвязки `gw.reserve` без тела модуля: разделы проходят проверку формы провода, подставной резерв
говорит настоящим конвертом и настоящими словами гостевого канала, ответчик зондов отдаёт пробы и ответы по факту,
служба хоста отвечает по договору `core/**`.

Цена ошибки: обвязка, которая сама нарушает провод, сделала бы красными тесты верного модуля (или зелёными —
неверного): каждый тест модуля стоит на ней.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.link import link_hosts
from awgbot.agent.wire.pair import guest
from awgbot.agent.wire.pair.words import WireError
from awgbot.agent.wire.quorum import addrs
from awgbot.agent.wire.quorum.probe import Probe
from awgbot.agent.wire.quorum.words import QView
from awgbot.core.link import api as link_api
from awgbot.core.net import api as net_api
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.model import QuoEnv
from awgbot.proto.release import LINE as REL_LINE, VERSION

from . import _make as M
from ._peer import Reserve, reply_to


class _Gateway:
    """Минимальный клиент гостевого канала по договору провода — только чтобы проверить подставной резерв."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock, self.key = sock, keys.guest_key(M.PSK)
        self.sock.settimeout(5)
        self.nonce, self.rsv_nonce, self.seq, self.buf = envelope.new_nonce(), b"", 0, b""

    def hello(self) -> None:
        kind, body = guest.encode(guest.GwHello(slot=M.SLOT, version=VERSION, line=REL_LINE))
        self.seq += 1
        self.sock.sendall(envelope.pack(self.key, kind, {**body, "nonce": envelope.nonce_b64(self.nonce)},
                                        now=0, seq=self.seq))

    def read(self) -> dict:
        while b"\n" not in self.buf:
            self.buf += self.sock.recv(65536)
        line, _, self.buf = self.buf.partition(b"\n")
        data = envelope.unpack(self.key, line, nonce=self.nonce)
        if not self.rsv_nonce:
            self.rsv_nonce = envelope.nonce_from(data.get("nonce"))
        return data

    def say(self, word: object) -> None:
        kind, body = guest.encode(word)  # type: ignore[arg-type]
        self.seq += 1
        self.sock.sendall(envelope.pack(self.key, kind, body, now=0, seq=self.seq, nonce=self.rsv_nonce))


def _pair() -> tuple[_Gateway, Reserve]:
    a, b = socket.socketpair()
    return _Gateway(a), Reserve(b, M.PSK, nonce_field=M.HANDSHAKE["nonce_field"], now=lambda: 0.0)


def test_the_sections_of_the_rig_pass_the_wire_check():
    """Раздел, который проверка формы отвергла бы, модулю бы не пришёл: тесты на нём проверяли бы невозможное."""
    sec, q = M.section(), M.qsection()
    assert sec.peer_name == M.PEER and sec.chan == M.CHAN and sec.tg is True
    assert set(q.probes) == {"h", "r"} and q.point.y == M.POINT_Y and q.l == M.LINE
    assert addrs.node_addr("a", M.NODE) == M.H_ADDR, "адрес зонда шлюза a3 — по адресному плану блока"
    assert addrs.responder_addr("a") == M.H_RESP and addrs.responder_addr("a", clone=True) == M.R_RESP
    assert link_hosts(M.LINK_NET) == (M.ZONE_SIDE, M.GW_SIDE)


def test_the_reserve_print_follows_the_peer_name():
    """Тесты отпечатка опираются на то, что имя второго сервера входит в отпечаток провода."""
    assert prints.reserve_print(M.section()) != prints.reserve_print(M.section(peer_name="Gamma"))
    assert prints.reserve_print(M.section()) == prints.reserve_print(M.section())


def test_the_reserve_reads_the_hello_and_its_first_word_carries_its_nonce():
    gw, rsv = _pair()
    gw.hello()
    hello = rsv.accept_hello()
    assert hello.slot == M.SLOT and rsv.gw_nonce == gw.nonce
    rsv.say(guest.GwState(state="idle", move=0, e=M.E))
    first = gw.read()
    assert first["t"] == "state" and envelope.nonce_from(first["nonce"]) == rsv.my_nonce
    rsv.say(guest.GwAddr(ip=M.NEW_IP))
    assert "nonce" not in gw.read(), "нонс — только в первом слове стороны"


def test_the_sync_barrier_returns_the_words_before_the_pong():
    gw, rsv = _pair()
    gw.hello()
    rsv.accept_hello()
    done: list[list] = []
    th = threading.Thread(target=lambda: done.append(rsv.sync()))
    th.start()
    ping = gw.read()
    assert ping["t"] == "ping"
    gw.say(QView(l="a", g=4, w="uns", since="2026-01-15T12:00:00+03:00", e=12))
    gw.say(guest.GwPong(n=str(ping["n"])))
    th.join(5)
    assert [type(w).__name__ for w in done[0]] == ["QView"]


def test_a_word_signed_with_a_foreign_nonce_is_refused_by_the_envelope():
    """Подставной резерв умеет слать повтор из прошлой сессии — и такой повтор настоящий конверт отвергает."""
    gw, rsv = _pair()
    gw.hello()
    rsv.accept_hello()
    rsv.say(guest.GwState(state="idle", move=0))
    gw.read()
    rsv.say_signed(guest.GwState(state="serving", move=1), envelope.new_nonce())
    with pytest.raises(envelope.EnvelopeError):
        gw.read()


def test_a_broken_word_of_the_gateway_is_a_wire_error_at_the_reserve():
    gw, rsv = _pair()
    gw.hello()
    rsv.accept_hello()
    rsv.say(guest.GwState(state="idle", move=0))
    gw.read()
    gw.seq += 1
    gw.sock.sendall(envelope.pack(gw.key, "qview", {"l": "a"}, now=0, seq=gw.seq, nonce=gw.rsv_nonce))
    with pytest.raises(WireError):
        rsv.read_word()


def test_the_probe_socket_gives_probes_and_takes_replies_by_fact():
    """Ответ подаётся, и тест ждёт, пока читатель (как задача зондов: `wait`, затем `recv`) вернётся к ожиданию."""
    net = M.Net()
    d = net.add_dgram(7, M.H_ADDR)
    got: list[bytes] = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            for s in net.wait([d], 1.0):
                try:
                    data = s.recv()
                except OSError:
                    return
                if data is not None:
                    got.append(data)
    th = threading.Thread(target=reader)
    th.start()
    assert d.wait_reader()
    p = Probe("a", 4, M.NODE, 12, "new", 1)
    d.send(p.encode(), (M.H_RESP, M.QPORT))
    assert d.probes(M.H_RESP) == [p] and d.probes(M.R_RESP) == []
    d.reply(reply_to(p, e=12), (M.H_RESP, M.QPORT))
    assert len(got) == 1
    stop.set()
    net.shutdown()
    th.join(5)
    assert not th.is_alive()


def test_the_host_scene_answers_by_the_core_contracts():
    """Ответы службы хоста проходят кодек договора `core/**` — модуль получает то, что дала бы служба хоста."""
    net = M.Net()
    scene = M.HostScene(net)
    net.host = scene.host
    link = scene.host.of("link", link_api.Api)
    zone = scene.host.of("zone", zone_api.Api)
    net_side = scene.host.of("net", net_api.Api)
    assert link.gw_rsv_state().conf is False
    assert link.gw_rsv_put("open", ("10.66.0.0/24",)).how == "opened" and scene.open
    assert link.gw_rsv_put("remove").how == "removed" and not scene.open and not scene.conf
    a, b = link.gw_rsv_transfer(), link.gw_rsv_transfer()
    assert b.rx > a.rx, "живой линк — счётчик приёма растёт"
    env = QuoEnv(role="gateway", port=M.QPORT)
    assert zone.quo_state(env).ns is False
    fd = net_side.socket("quo_probe", addr=M.H_ADDR)
    assert scene.net.dgrams[fd].addr == M.H_ADDR
    assert net.probe(M.H_ADDR).addr == M.H_ADDR, "шов probe берёт дескриптор у службы хоста"


def test_the_dial_seam_gives_a_connected_pair():
    net = M.Net()
    mine = net.dial(M.ZONE_SIDE, M.CHAN, 5)
    theirs = net.wait_dial(1)
    assert mine.write(b"x\n", 5)
    assert theirs.recv(2) == b"x\n" and net.dials == [(M.ZONE_SIDE, M.CHAN)]
    theirs.sendall(b"y\n")
    assert mine.readline(64, 5) == b"y\n"
    mine.close()
    theirs.close()

"""Самопроверка стенда канала (`_make.py`) без тела модуля: адреса линков на петле, готовность слушателя, соединение
подставного шлюза против игрушечного сервера на петле, слово мимо словаря, запуск и остановка долгой задачи.

Цена ошибки: стенд принимает «сервер закрыл соединение» за «сервер молчит» (или наоборот) — тест «ни байта
стороне чужой формы» проходит всегда; готовность слушателя видна раньше, чем он встал, — тесты падают на гонке
стенда, а не на модуле; слово мимо словаря подписано не тем нонсом — тест «чужой нонс рвёт сессию» проверяет
стенд.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.agent.kernel.sched import Task
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock
from tests5.slots._make import Gw, sides

from ._make import Conn, Listener, again, free_port, listen_addrs, listening, loop_cidr, loop_ok, raw_word, until

SRV_NONCE = b"\x07" * envelope.NONCE_BYTES
ROLE = {"active": False, "standby": False, "name": "srv-one", "lan_virtual": [], "server": VERSION, "line": LINE,
        "adapters": []}


def test_the_link_nets_of_the_slots_are_on_the_loopback():
    assert sides(loop_cidr(1)) == ("127.0.0.1", "127.0.0.2")
    assert sides(loop_cidr(2)) == ("127.0.0.5", "127.0.0.6")
    assert loop_ok("127.0.0.1")
    assert not loop_ok("192.0.2.1"), "адрес документации поднят на машине — подмена «линк не поднят» не годится"


def test_the_readiness_is_the_listening_socket_itself():
    port = free_port()
    assert not listening("127.0.0.1", port)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    if listen_addrs(port) is not None:                  # Linux: видно состояние LISTEN, а не просто привязку
        assert not listening("127.0.0.1", port), "привязанный, но не слушающий сокет принят за слушатель"
    srv.listen(1)
    assert listening("127.0.0.1", port)
    seen = listen_addrs(port)
    assert seen is None or seen == {"127.0.0.1"}
    srv.close()
    assert not listening("127.0.0.1", port)


class _Toy:
    """Игрушечный сервер одного соединения: читает первую строку и делает `act(conn, line)`."""

    def __init__(self, act):
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.act = act
        self.lines: list[bytes] = []
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn, _ = self.srv.accept()
        with conn:
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            line, _, rest = buf.partition(b"\n")
            self.lines.append(line + b"\n")
            self.act(conn, line + b"\n", rest)
        self.srv.close()


def _role_then(gw, more=b""):
    def act(conn, line, rest):
        raw = envelope.unpack(gw.key, line)
        nonce = envelope.nonce_from(raw["nonce"])
        body = kinds.build("role", {**ROLE, "nonce": envelope.nonce_b64(SRV_NONCE)})
        conn.sendall(envelope.pack(gw.key, "role", body, now=1_700_000_000, seq=0, nonce=nonce) + more)
    return act


def test_the_connection_opens_a_session_and_sees_the_close():
    gw = Gw(1, FakeClock())
    toy = _Toy(_role_then(gw))
    conn = Conn(gw, "127.0.0.1", toy.port)
    role = conn.open()
    assert role.kind == "role" and gw.server_nonce == SRV_NONCE
    assert conn.closed() and [m.kind for m in conn.got] == ["role"]
    conn.close()


def test_a_silent_close_is_not_a_byte():
    gw = Gw(1, FakeClock())
    toy = _Toy(lambda conn, line, rest: None)
    conn = Conn(gw, "127.0.0.1", toy.port)
    conn.hello(gw.hello_42())
    assert conn.rest() == b""
    assert envelope.unpack(gw.key, toy.lines[0])["agent"] == "4.2.0"
    conn.close()


def test_bytes_before_the_close_are_not_silence():
    gw = Gw(1, FakeClock())
    toy = _Toy(_role_then(gw))
    conn = Conn(gw, "127.0.0.1", toy.port)
    conn.hello()
    assert conn.rest() != b"", "строка сервера перед закрытием потеряна — «ни байта» проходило бы всегда"
    conn.close()


def test_a_server_that_neither_answers_nor_closes_is_a_failure():
    gw = Gw(1, FakeClock())
    hold = threading.Event()
    toy = _Toy(lambda conn, line, rest: hold.wait(5))
    conn = Conn(gw, "127.0.0.1", toy.port)
    conn.hello()
    with pytest.raises(AssertionError):
        conn.rest(timeout=0.3)
    hold.set()
    conn.close()


def test_a_word_beside_the_vocabulary_is_signed_as_asked():
    gw = Gw(1, FakeClock())
    gw.server_nonce = SRV_NONCE
    gw.hello()
    line = raw_word(gw, "zz_later", {"x": 1})
    raw = envelope.unpack(gw.key, line, nonce=SRV_NONCE)
    assert (raw["t"], raw["seq"], raw["x"]) == ("zz_later", 1, 1)
    replay = raw_word(gw, "snap", {}, seq=1)
    with pytest.raises(envelope.EnvelopeError) as e:
        envelope.unpack(gw.key, replay, last_seq=1, nonce=SRV_NONCE)
    assert e.value.code == "replay"
    own = raw_word(gw, "snap", {}, nonce=gw.nonce)
    with pytest.raises(envelope.EnvelopeError):
        envelope.unpack(gw.key, own, nonce=SRV_NONCE)


def test_the_same_gateway_again_has_the_key_and_a_fresh_count():
    gw = Gw(3, FakeClock())
    gw.hello()
    gw.hello()
    fresh = again(gw, line="6.0.0", agent="6.0.0")
    assert fresh.key == gw.key and fresh.seq == -1 and fresh.server_nonce == b""
    assert kinds.first("gateway", envelope.unpack(fresh.key, fresh.hello())) == kinds.First("hello", "6.0.0",
                                                                                           "6.0.0")


def test_the_task_runs_until_stop_and_its_failure_is_kept():
    started = threading.Event()

    def run(stop):
        started.set()
        stop.wait()
    lst = Listener(Task(name="slots.channel", run=run))
    assert started.wait(5)
    assert lst.halt() and lst.error is None

    def broken(stop):
        raise RuntimeError("DUMMY")
    bad = Listener(Task(name="slots.channel", run=broken))
    assert bad.halt() and isinstance(bad.error, RuntimeError)


def test_until_returns_on_the_fact():
    box = {"n": 0}

    def tick():
        box["n"] += 1
        return box["n"] >= 3
    assert until(tick) is True
    assert until(lambda: False, timeout=0.05) is False

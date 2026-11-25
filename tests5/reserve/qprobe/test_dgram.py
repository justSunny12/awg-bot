"""Шов датаграмм кворума над сокетом из дескриптора: отправка, приём, смена и закрытие сокета.

Цена ошибки: датаграмма, не ушедшая из своего сокета, считается молчанием второй стороны, а не своей слепотой;
датаграмма длиннее потолка обрезается и принимается за годную пробу; закрытый сокет крутит поток приёма вхолостую;
дескриптор, из которого сокет не собрался, утекает.

Сокеты — настоящие UDP на петле (сети нет), сроки приёма — доли секунды.
"""
from __future__ import annotations

import errno
import os
import select
import socket
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.agent.reserve.quorum import dgram as dgram_module
from awgbot.agent.reserve.quorum.dgram import HostDgram
from awgbot.proto.types import Fd
from awgbot.agent.wire.quorum.probe import MAX_DGRAM

LOOP = "127.0.0.1"
WAIT_S = 2.0                             # потолок ожидания датаграммы, которая уже послана
QUIET_S = 0.2                            # срок приёма там, где датаграммы не будет


def _udp() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((LOOP, 0))
    s.settimeout(WAIT_S)
    return s


def _fd_of(s: socket.socket) -> int:
    return os.dup(s.fileno())


@pytest.fixture
def peer():
    s = _udp()
    yield s
    s.close()


@pytest.fixture
def mine():
    """Шов с принятым сокетом и адрес этого сокета."""
    s = _udp()
    d = HostDgram()
    d.adopt(_fd_of(s))
    addr = s.getsockname()
    s.close()                            # копия дескриптора — у шва: сокет жив
    yield d, addr
    d.close()


def _closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


# ── без сокета ───────────────────────────────────────────────────────────────

def test_before_adopt_send_is_false_and_recv_waits_the_timeout(peer):
    d = HostDgram()
    assert d.send(b"ping", peer.getsockname()) is False
    began = time.monotonic()
    assert d.recv(QUIET_S) is None
    assert time.monotonic() - began >= QUIET_S * 0.9, "приём без сокета вернулся раньше срока: холостой круг"


# ── обмен ────────────────────────────────────────────────────────────────────

def test_a_datagram_goes_both_ways_and_names_its_sender(mine, peer):
    d, addr = mine
    assert d.send(b"ping", peer.getsockname()) is True
    assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr)
    peer.sendto(b"pong", addr)
    assert d.recv(WAIT_S) == (b"pong", peer.getsockname())


def test_recv_without_a_datagram_is_none(mine):
    d, _ = mine
    assert d.recv(QUIET_S) is None
    assert d.recv(0) is None


def test_a_datagram_over_the_ceiling_is_not_cut_to_it(mine, peer):
    d, addr = mine
    peer.sendto(b"x" * 600, addr)
    got = d.recv(WAIT_S)
    assert got is not None and len(got[0]) > MAX_DGRAM, "длинная датаграмма обрезана до потолка и сойдёт за годную"


def test_send_over_the_ceiling_is_a_value_error(mine, peer):
    d, _ = mine
    with pytest.raises(ValueError):
        d.send(b"x" * (MAX_DGRAM + 1), peer.getsockname())
    with pytest.raises(ValueError):
        HostDgram().send(b"x" * (MAX_DGRAM + 1), peer.getsockname())
    assert d.send(b"x" * MAX_DGRAM, peer.getsockname()) is True


def test_send_refused_by_the_system_is_false_and_the_next_one_goes(mine, peer):
    d, addr = mine
    # широковещательный адрес без разрешения сокету — отказ системы
    assert d.send(b"ping", ("255.255.255.255", peer.getsockname()[1])) is False
    assert d.send(b"ping", peer.getsockname()) is True
    assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr)


# ── закрытие и смена сокета ──────────────────────────────────────────────────

def test_after_close_the_seam_is_blind_and_can_adopt_again(mine, peer):
    d, _ = mine
    d.close()
    assert d.send(b"ping", peer.getsockname()) is False
    began = time.monotonic()
    assert d.recv(QUIET_S) is None
    assert time.monotonic() - began >= QUIET_S * 0.9
    d.close()
    s = _udp()
    d.adopt(_fd_of(s))
    addr = s.getsockname()
    s.close()
    assert d.send(b"ping", peer.getsockname()) is True
    assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr)
    peer.sendto(b"pong", addr)
    assert d.recv(WAIT_S) == (b"pong", peer.getsockname())


def test_adopt_over_a_standing_socket_closes_the_former(peer):
    first, second = _udp(), _udp()
    fd1, fd2 = _fd_of(first), _fd_of(second)
    addr2 = second.getsockname()
    first.close()
    second.close()
    d = HostDgram()
    d.adopt(fd1)
    d.adopt(fd2)
    try:
        assert _closed(fd1), "прежний сокет остался открытым"
        assert d.send(b"ping", peer.getsockname()) is True
        assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr2)
    finally:
        d.close()


def test_adopt_of_a_descriptor_that_is_no_socket_closes_it_and_leaves_no_socket(tmp_path, peer):
    fd = os.open(tmp_path / "plain", os.O_CREAT | os.O_RDWR)
    d = HostDgram()
    with pytest.raises(OSError):
        d.adopt(fd)
    assert _closed(fd), "дескриптор, из которого сокет не собрался, утёк"
    assert d.send(b"ping", peer.getsockname()) is False
    assert d.recv(0) is None


def test_a_failed_adopt_keeps_the_former_socket(tmp_path, mine, peer):
    d, addr = mine
    fd = os.open(tmp_path / "plain", os.O_CREAT | os.O_RDWR)
    with pytest.raises(OSError):
        d.adopt(fd)
    assert d.send(b"ping", peer.getsockname()) is True
    assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr)


def test_adopt_of_a_number_that_is_no_descriptor_is_an_os_error_and_leaves_no_socket(peer):
    d = HostDgram()
    with pytest.raises(OSError):
        d.adopt(Fd(-1))
    assert d.send(b"ping", peer.getsockname()) is False
    assert d.recv(0) is None


def test_adopt_of_a_number_that_is_no_descriptor_keeps_the_former_socket(mine, peer):
    d, addr = mine
    with pytest.raises(OSError):
        d.adopt(Fd(-1))
    assert d.send(b"ping", peer.getsockname()) is True
    assert peer.recvfrom(MAX_DGRAM) == (b"ping", addr)
    peer.sendto(b"pong", addr)
    assert d.recv(WAIT_S) == (b"pong", peer.getsockname())


def test_a_socket_adopted_from_another_thread_is_seen_within_a_step(peer):
    d = HostDgram()
    got: list[object] = []
    began = threading.Event()

    def reader() -> None:
        began.set()
        got.append(d.recv(5.0))

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    assert began.wait(WAIT_S)
    s = _udp()
    try:
        d.adopt(_fd_of(s))
        peer.sendto(b"pong", s.getsockname())    # лежит в очереди сокета, пока приём не возьмёт новый сокет
        t.join(WAIT_S * 2)
        assert got == [(b"pong", peer.getsockname())], "приём не увидел сокет, принятый после начала ожидания"
    finally:
        s.close()
        d.close()


# ── срок приёма на стоящем сокете ────────────────────────────────────────────

Mine = tuple[HostDgram, Any]
Polled = tuple[list[Any], list[Any], list[Any]]


def test_an_adopted_socket_is_made_non_blocking() -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)     # без срока: дескриптор блокирующий
    s.bind((LOOP, 0))
    fd = _fd_of(s)
    s.close()
    assert os.get_blocking(fd) is True
    d = HostDgram()
    d.adopt(Fd(fd))
    try:
        assert os.get_blocking(fd) is False, "принятый сокет остался блокирующим: отправка может встать"
    finally:
        d.close()


def test_recv_on_a_socket_without_a_datagram_waits_the_timeout_and_no_longer(mine: Mine) -> None:
    d, _ = mine
    began = time.monotonic()
    assert d.recv(QUIET_S) is None
    took = time.monotonic() - began
    assert took >= QUIET_S * 0.9, "приём на молчащем сокете вернулся раньше срока: холостой круг у вызывающего"
    assert took < QUIET_S + 0.5, "приём ждал дольше срока"


# ── сокет меняют под рукой ───────────────────────────────────────────────────

@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Ожидание шва под рукой теста: отметка входа в ожидание на сокете, вмешательство перед ним, подменный исход.
    Пауза без сокета (пустой перечень) идёт настоящая."""
    state = SimpleNamespace(entered=threading.Event(), before=None, answer=None, steps=[])

    def waiting(r: list[Any], w: list[Any], x: list[Any], timeout: float | None = None) -> Polled:
        if r:
            state.steps.append(timeout)
            before, state.before = state.before, None
            if before is not None:
                before()
            state.entered.set()
            if state.answer is not None:
                answer: Polled = state.answer(r)
                return answer
        return select.select(r, w, x, timeout)

    monkeypatch.setattr(dgram_module, "select", SimpleNamespace(select=waiting))
    return state


def test_a_socket_closed_between_taking_it_and_waiting_is_as_no_socket(mine: Mine, waits: SimpleNamespace) -> None:
    d, _ = mine
    waits.before = d.close
    began = time.monotonic()
    assert d.recv(QUIET_S) is None
    assert time.monotonic() - began >= QUIET_S * 0.9, "закрытый под рукой сокет вернул приём раньше срока"


def test_a_wait_refused_by_the_system_is_as_no_socket(mine: Mine, waits: SimpleNamespace) -> None:
    d, _ = mine

    def refuse(_r: list[Any]) -> Polled:
        raise OSError(errno.EBADF, "DUMMY")

    waits.answer = refuse
    began = time.monotonic()
    assert d.recv(QUIET_S) is None
    assert time.monotonic() - began >= QUIET_S * 0.9, "отказ ожидания вернул приём раньше срока: холостой круг"


def test_a_long_wait_goes_in_steps_of_a_second_at_most_and_lasts_the_whole_timeout(
        mine: Mine, waits: SimpleNamespace) -> None:
    d, _ = mine
    waits.answer = lambda r: ([], [], [])                # шаг без датаграммы — сразу, без настоящего ожидания
    assert d.recv(2.5) is None
    assert waits.steps == [1.0, 1.0, 0.5], "ожидание не шагами до секунды либо кончилось раньше срока"


def test_readiness_without_a_datagram_is_none(mine: Mine, waits: SimpleNamespace) -> None:
    d, _ = mine
    waits.answer = lambda r: (list(r), [], [])
    assert d.recv(QUIET_S) is None


def test_adopt_closes_the_former_socket_at_once_while_a_reader_waits_on_it(waits: SimpleNamespace) -> None:
    first, second = _udp(), _udp()
    fd1, fd2 = _fd_of(first), _fd_of(second)
    first.close()
    second.close()
    d = HostDgram()
    d.adopt(Fd(fd1))
    t = threading.Thread(target=d.recv, args=(1.0,), daemon=True)
    t.start()
    try:
        assert waits.entered.wait(WAIT_S)
        d.adopt(Fd(fd2))
        assert _closed(fd1), "прежний сокет жив, пока его держит поток приёма"
    finally:
        d.close()
        t.join(WAIT_S * 2)


def test_close_closes_the_socket_at_once_while_a_reader_waits_on_it_and_the_reader_ends_with_none(
        waits: SimpleNamespace) -> None:
    s = _udp()
    fd = _fd_of(s)
    s.close()
    d = HostDgram()
    d.adopt(Fd(fd))
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(d.recv(1.0)), daemon=True)
    t.start()
    assert waits.entered.wait(WAIT_S)
    d.close()
    assert _closed(fd), "сокет жив после закрытия, пока его держит поток приёма"
    t.join(WAIT_S * 2)
    assert got == [None], "приём, под которым закрыли сокет, не кончился ответом «ничего»"

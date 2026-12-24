"""Соединение канала сервер ↔ шлюз (`wire.sockconn.SockConn`) с обеих сторон: ожидание без срока — одно, без шага;
закрытие из другого потока будит ждущих чтение и запись сразу, в том числе когда `shutdown` сокета `select` не будит
(слушающий сокет на macOS, сокет, уже не соединённый); срок строки держит и соединение, капающее по байту, — у
слушателя сервера и у клиента шлюза одинаково; пара сокетов побудки закрывается вместе с соединением.

Ожидания считает подставной `select` (`_selects.Selects`), а не часы теста.

Цена ошибки: простаивающий канал будит процесс раз в секунду на каждое соединение; шлюз держит соединение, капающее
без перевода строки, до предела длины строки; дескрипторы побудки копятся с каждым соединением.
"""
from __future__ import annotations

import os
import socket
import threading
import time
from typing import Any, Callable

import pytest

from awgbot.agent.gw.channel.transport import Tcp as GwTcp
from awgbot.agent.wire.sockconn import SockConn, TooLong

from ._selects import Selects

READER = "test-sock-reader"
WRITER = "test-sock-writer"
LIMIT_S = 5.0

# два вида одного соединения: как его строит слушатель сервера и как клиент шлюза (`Tcp.connect`)
MAKERS: dict[str, Callable[..., SockConn]] = {
    "server": lambda sock, **kw: SockConn(sock, local="192.0.2.1", peer="192.0.2.2", **{"clock": time.monotonic, **kw}),
    "gateway": lambda sock, **kw: SockConn(sock, **{"clock": time.monotonic, **kw}),
}


class _NoShut(socket.socket):
    """Сокет, чей `shutdown` ничего не делает: так ведёт себя система, где `shutdown` не будит `select`."""

    def shutdown(self, how: int) -> None:
        return None


def _pair(*, noshut: bool = False) -> tuple[socket.socket, socket.socket]:
    a, b = socket.socketpair()
    if noshut:
        a = _NoShut(fileno=a.detach())
    return a, b


def _until(fact: Callable[[], bool]) -> bool:
    done = threading.Event()
    for _ in range(int(LIMIT_S / 0.005)):
        if fact():
            return True
        done.wait(0.005)
    return fact()


def _in_thread(name: str, fn: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    out: list[Any] = []

    def body() -> None:
        try:
            out.append(fn())
        except TooLong:
            out.append("too_long")

    t = threading.Thread(target=body, name=name, daemon=True)
    t.start()
    return t, out


def _pair_closed(conn: SockConn) -> bool:
    wake = conn._wake
    return wake._r.fileno() == -1 and wake._w.fileno() == -1


@pytest.mark.parametrize("side", MAKERS)
@pytest.mark.parametrize("noshut", [False, True], ids=["shutdown", "no-shutdown"])
def test_a_reader_without_a_term_waits_once_and_the_close_wakes_it(monkeypatch, side, noshut):
    sel = Selects(monkeypatch, READER)
    a, b = _pair(noshut=noshut)
    conn = MAKERS[side](a)
    reader, out = _in_thread(READER, lambda: conn.readline(1 << 16, None))
    try:
        assert _until(lambda: sel.parked(READER)), f"чтение без срока ждёт шагами: {sel.asked(READER)}"
        conn.close()
        reader.join(LIMIT_S)
        assert not reader.is_alive(), "закрытие не разбудило читающий поток"
        assert out == [b""]
        assert sel.asked(READER) == [None], f"читающий поток просыпался до закрытия: {sel.asked(READER)}"
        assert _pair_closed(conn), "пара побудки пережила соединение"
    finally:
        conn.close()
        b.close()


@pytest.mark.parametrize("side", MAKERS)
def test_a_line_dripping_byte_by_byte_ends_at_its_term_on_both_sides(side):
    a, b = socket.socketpair()
    stop = threading.Event()

    def drip() -> None:
        while not stop.is_set():
            try:
                b.send(b"x")
            except OSError:
                return

    t = [0.0]

    def clock() -> float:
        t[0] += 1.0
        return t[0]

    conn = MAKERS[side](a, clock=clock)
    dripper = threading.Thread(target=drip, daemon=True)
    dripper.start()
    reader, out = _in_thread(READER, lambda: conn.readline(1 << 24, 5.0))
    reader.join(LIMIT_S * 2)
    stop.set()
    conn.close()
    b.close()
    assert out == [None], f"срок строки не держит соединение, капающее без перевода строки: {out}"


@pytest.mark.parametrize("noshut", [False, True], ids=["shutdown", "no-shutdown"])
def test_a_writer_waiting_for_room_waits_its_whole_term_and_the_close_wakes_it(monkeypatch, noshut):
    sel = Selects(monkeypatch, WRITER)
    a, b = _pair(noshut=noshut)
    conn = SockConn(a, clock=time.monotonic)
    writer, out = _in_thread(WRITER, lambda: conn.write(b"x" * (8 << 20), 600.0))
    try:
        assert _until(lambda: sel.inside(WRITER) and len(sel.asked(WRITER)) > 1), "запись не упёрлась в буфер"
        conn.close()
        writer.join(LIMIT_S)
        assert not writer.is_alive(), "закрытие не разбудило пишущий поток"
        assert out == [False]
        assert set(sel.asked(WRITER)) == {600.0}, f"запись ждёт шагами, а не своим сроком: {sel.asked(WRITER)}"
        assert _pair_closed(conn)
    finally:
        conn.close()
        b.close()


def test_the_wake_pair_is_closed_with_its_connection_and_does_not_pile_up(monkeypatch):
    sel = Selects(monkeypatch, READER)
    a, b = socket.socketpair()
    idle = SockConn(a, clock=time.monotonic)
    idle.close()
    idle.close()                                       # повтор — ничего
    b.close()
    assert _pair_closed(idle), "пара побудки соединения без ждущих не закрыта"
    before = len(os.listdir("/dev/fd"))
    for _ in range(20):
        a, b = socket.socketpair()
        conn = SockConn(a, clock=time.monotonic)
        reader, _out = _in_thread(READER, lambda: conn.readline(64, None))
        assert _until(lambda: sel.parked(READER))
        conn.close()
        reader.join(LIMIT_S)
        b.close()
        assert not reader.is_alive() and _pair_closed(conn)
    assert len(os.listdir("/dev/fd")) <= before, "дескрипторы побудки копятся"


def test_the_gateway_connect_gives_the_shared_connection():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        conn = GwTcp().connect("127.0.0.1", srv.getsockname()[1], 5.0)
        peer, _ = srv.accept()
        try:
            assert isinstance(conn, SockConn)
            peer.sendall(b"hello\n")
            assert conn.readline(64, 5.0) == b"hello\n"
        finally:
            conn.close()
            peer.close()

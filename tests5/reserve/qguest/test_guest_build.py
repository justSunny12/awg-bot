"""Сборка гостя целиком: исполнение `GuestQuorum`, стыки типами, настоящий сокет ответчика на петле.

Цена ошибки: общая сборка гостя получает не тот вход такта или долгой задачи; занятый порт оставляет за собой
открытый дескриптор на каждый повтор; закрытый ответчик держит порт.
"""
from __future__ import annotations

import logging
import os
import socket
import threading

import pytest

from awgbot.agent.reserve.quorum import guest_build
from awgbot.agent.reserve.quorum.dgram import HostDgram
from awgbot.agent.reserve.quorum.guest_build import GuestQuo, open_udp
from awgbot.agent.reserve.quorum.guest_side import GuestSide
from awgbot.agent.reserve.quorum.sockets import Sockets
from awgbot.agent.wire.quorum.addrs import responder_addr
from awgbot.proto.types import Addr4, Port
from tests5.reserve.qsock._make import PORT

from ._make import LOGGER, MEMBERS, OPEN_UDP, Opener, build, codes, door, opens, whole

LOOP = Addr4("127.0.0.1")


def _port_of(fd: int) -> int:
    """Порт, к которому привязан дескриптор (сам дескриптор не тронут)."""
    twin = socket.socket(fileno=os.dup(fd))
    try:
        return int(twin.getsockname()[1])
    finally:
        twin.close()


def _send(port: int, data: bytes) -> None:
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        out.sendto(data, (str(LOOP), port))
    finally:
        out.close()


# ── сборка ───────────────────────────────────────────────────────────────────
def test_the_seams_fit_by_types(tmp_path):
    """Цена ошибки: сторона гостя не подходит обороту, а сборка — договору общей сборки гостя."""
    rig = build(tmp_path)
    assert door(rig.side) is rig.side and whole(rig.quo) is rig.quo
    assert opens(open_udp) is open_udp and OPEN_UDP is open_udp


def test_the_build_gives_the_side_and_the_task_and_opens_nothing(tmp_path):
    """Цена ошибки: сборка сама открывает сокет или поток до старта движка."""
    before = threading.active_count()
    rig = build(tmp_path, start=False)
    assert isinstance(rig.quo, GuestQuo) and isinstance(rig.quo.side, GuestSide) and isinstance(rig.quo.task, Sockets)
    assert threading.active_count() == before
    assert rig.opener.calls == [] and rig.net.names("dgram.adopt", "dgram.recv", "dgram.send") == []


def test_the_entries_of_the_whole_are_the_entries_of_the_side(tmp_path):
    """Цена ошибки: слово хозяина и такт общей сборки гостя до стороны лидера не доходят."""
    rig = build(tmp_path)
    assert rig.quo.phase() == "waiting"
    rig.quo.members_in("a", MEMBERS, None, PORT, True)
    assert rig.quo.phase() == "voting"
    rig.quo.tick()
    assert rig.counts == [(0, 3, 2)] and rig.quo.side.count() == (0, 3, 2)


def test_without_a_named_seam_the_build_opens_the_socket_itself(tmp_path, monkeypatch, caplog):
    """Цена ошибки: гость без названного шва остаётся без ответчика."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    spy = Opener()
    monkeypatch.setattr(guest_build, "open_udp", spy)
    rig = build(tmp_path, spy=False).word()
    rig.turn()
    assert spy.calls == [(responder_addr("a", clone=True), PORT)] and "resp_open" in codes(caplog)


# ── настоящий сокет на петле ─────────────────────────────────────────────────
def test_the_opened_socket_is_adopted_and_reads_a_datagram():
    """Цена ошибки: дескриптор своего сокета шов не берёт, и ответчик клона глух."""
    net = HostDgram()
    fd = open_udp(LOOP, Port(0))
    port = _port_of(int(fd))
    net.adopt(fd)
    try:
        _send(port, b"DUMMY")
        got = net.recv(2.0)
        assert got is not None and got[0] == b"DUMMY" and got[1][0] == LOOP
    finally:
        net.close()


def test_a_busy_port_is_refused_and_leaves_the_first_socket_alone():
    """Цена ошибки: каждый отказ открытия оставляет дескриптор, а первый сокет перестаёт слышать."""
    net = HostDgram()
    fd = open_udp(LOOP, Port(0))
    port = _port_of(int(fd))
    net.adopt(fd)
    try:
        with pytest.raises(OSError):
            open_udp(LOOP, Port(port))
        _send(port, b"DUMMY")
        got = net.recv(2.0)
        assert got is not None and got[0] == b"DUMMY", "порт после отказа слушает первый сокет"
    finally:
        net.close()
    again = open_udp(LOOP, Port(port))
    os.close(int(again))


def test_after_the_close_the_port_is_free():
    """Цена ошибки: закрытый ответчик держит порт, и повторный запуск задачи его не откроет."""
    net = HostDgram()
    fd = open_udp(LOOP, Port(0))
    port = _port_of(int(fd))
    net.adopt(fd)
    net.close()
    again = open_udp(LOOP, Port(port))
    try:
        assert _port_of(int(again)) == port
    finally:
        os.close(int(again))

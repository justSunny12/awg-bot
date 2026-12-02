"""Линк и часы стенда между процессами: каталог сокетов линка и файл «сейчас» мира.

Цена ошибки: роли пары живут в разных процессах; канал, который соединяет без слушателя или теряет строку,
даёт зелёный эталон там, где в работе связи нет; снятый слушатель, чей файл остался, виден миру как живой; часы
роли, отставшие от мира или прочитанные обрывком, сдвигают сроки агента — эталон сходится случайно или падает
не там.
"""
from __future__ import annotations

import multiprocessing
import threading
from datetime import timedelta
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from awgbot.agent.gw.channel import transport as gw_transport
from awgbot.agent.slots.channel import transport as srv_transport
from tests5.bot.screens.kit.clockfile import RoleClock, WorldClock
from tests5.bot.screens.kit.link import LinkDir
from tests5.kit.clock import T0

LINK_SRV = "192.0.2.1"                 # адрес сервера в /30 линка
LINK_GW = "192.0.2.2"
PORT = 8443
LIMIT = 4096
JOIN_S = 10.0                          # предел ожидания дочернего процесса — от зависания, не срок поведения

_ctx = multiprocessing.get_context("forkserver")


@pytest.fixture
def link(sockdir: str) -> LinkDir:
    return LinkDir(Path(sockdir) / "link")


# --- линк ---------------------------------------------------------------------------------------------------------


def test_without_a_listener_the_gateway_is_refused_like_tcp(link):
    with pytest.raises(ConnectionRefusedError):
        link.connect(LINK_SRV, PORT, 1.0)


def test_a_listener_gives_a_connected_pair_with_link_addresses(link):
    lis = link.listen(LINK_SRV, PORT)
    gw = link.connect(LINK_SRV, PORT, 1.0)
    srv = lis.accept(1.0)
    assert isinstance(gw, gw_transport.SockConn) and isinstance(srv, srv_transport.SockConn)
    assert (srv.local, srv.peer) == (LINK_SRV, LINK_GW)
    try:
        assert gw.write(b"hello\n", 1.0) and srv.readline(LIMIT, 1.0) == b"hello\n"
        assert srv.write(b"back\n", 1.0) and gw.readline(LIMIT, 1.0) == b"back\n"
        gw.close()
        assert srv.readline(LIMIT, 1.0) == b""                  # конец соединения виден второй стороне
    finally:
        srv.close()
        lis.close()


def test_a_taken_address_is_refused_like_a_busy_port(link):
    lis = link.listen(LINK_SRV, PORT)
    try:
        with pytest.raises(OSError):
            link.listen(LINK_SRV, PORT)
        assert link.listening() == [(LINK_SRV, PORT)]
    finally:
        lis.close()


def test_a_closed_listener_removes_its_file_and_takes_no_connections(link):
    lis = link.listen(LINK_SRV, PORT)
    other = link.listen("192.0.2.5", PORT)
    assert link.listening() == [(LINK_SRV, PORT), ("192.0.2.5", PORT)]
    lis.close()
    lis.close()                                                 # повторное закрытие — без ошибки
    assert link.listening() == [("192.0.2.5", PORT)]
    other.close()
    assert link.listening() == []
    assert not any(Path(link.path).glob("192.0.2.*"))
    with pytest.raises(ConnectionRefusedError):
        link.connect(LINK_SRV, PORT, 1.0)
    assert lis.accept(1.0) is None
    again = link.listen(LINK_SRV, PORT)                         # снятый адрес можно слушать заново
    again.close()


def test_closing_wakes_a_waiting_accept(link):
    lis = link.listen(LINK_SRV, PORT)
    got: list[object] = []
    waiting = threading.Thread(target=lambda: got.append(lis.accept(60.0)))
    waiting.start()
    lis.close()
    waiting.join(JOIN_S)
    assert not waiting.is_alive() and got == [None]


def test_dialed_keeps_the_order_of_dialing_including_refused(link):
    lis = link.listen(LINK_SRV, PORT)
    conns = [link.connect(LINK_SRV, PORT, 1.0)]
    with pytest.raises(ConnectionRefusedError):
        link.connect("192.0.2.9", PORT, 1.0)
    conns.append(link.connect(LINK_SRV, PORT, 1.0))
    try:
        assert link.dialed == [(LINK_SRV, PORT), ("192.0.2.9", PORT), (LINK_SRV, PORT)]
    finally:
        for c in conns:
            c.close()
        lis.close()


def _dial(link: LinkDir, conn: Connection) -> None:
    gw = link.connect(LINK_SRV, PORT, 1.0)
    gw.write(b"from-gateway\n", 1.0)
    conn.send(gw.readline(LIMIT, JOIN_S))
    gw.close()


def test_the_gateway_dials_from_another_process(link):
    lis = link.listen(LINK_SRV, PORT)
    mine, theirs = _ctx.Pipe()
    child = _ctx.Process(target=_dial, args=(link, theirs))
    child.start()
    try:
        srv = lis.accept(JOIN_S)
        assert srv is not None and srv.readline(LIMIT, JOIN_S) == b"from-gateway\n"
        assert srv.write(b"from-server\n", 1.0)
        assert mine.recv() == b"from-server\n"
        srv.close()
    finally:
        child.join(JOIN_S)
        lis.close()
    assert child.exitcode == 0
    assert link.dialed == [(LINK_SRV, PORT)]                   # набор из другого процесса виден миру


# --- часы ---------------------------------------------------------------------------------------------------------


def _reader(path: Path, conn: Connection) -> None:
    """Процесс роли: на каждую просьбу — «сейчас» своих часов; сам момент сюда не присылают."""
    clock = RoleClock(path)
    while conn.recv():
        conn.send((clock.now(), clock.moment(), clock.monotonic()))


def test_two_processes_see_the_world_moment_after_shift(tmp_path):
    world = WorldClock(tmp_path / "now")
    pipes, procs = [], []
    for _ in range(2):
        mine, theirs = _ctx.Pipe()
        proc = _ctx.Process(target=_reader, args=(world.path, theirs))
        proc.start()
        pipes.append(mine)
        procs.append(proc)
    try:
        for step in (None, {"minutes": 5}, {"days": 3, "seconds": 1}):
            if step is not None:
                world.shift(**step)
            for p in pipes:
                p.send(True)
            for p in pipes:
                at, moment, mono = p.recv()
                assert at == world.now() and at.tzinfo == world.now().tzinfo
                assert moment == world.moment() and mono == world.monotonic()
    finally:
        for p in pipes:
            p.send(False)
        for proc in procs:
            proc.join(JOIN_S)
    assert [proc.exitcode for proc in procs] == [0, 0]


def test_the_world_clock_does_not_go_back_and_the_file_keeps_the_moment(tmp_path):
    world = WorldClock(tmp_path / "now")
    role = RoleClock(world.path)
    world.shift(hours=2)
    with pytest.raises(ValueError):
        world.shift(hours=-1)
    with pytest.raises(ValueError):
        world.set(T0)
    assert role.now() == T0 + timedelta(hours=2)


def test_the_role_clock_does_not_move_and_refuses_a_moment_from_the_past(tmp_path):
    world = WorldClock(tmp_path / "now")
    role = RoleClock(world.path)
    with pytest.raises(AssertionError):
        role.shift(minutes=1)
    with pytest.raises(AssertionError):
        role.set(T0 + timedelta(minutes=1))
    world.shift(minutes=10)
    assert role.now() == T0 + timedelta(minutes=10)
    WorldClock(world.path)                                      # чужая запись вернула момент назад
    with pytest.raises(AssertionError):
        role.now()


def test_the_role_reads_the_file_only_after_a_write_of_the_world(tmp_path):
    world = WorldClock(tmp_path / "now")
    role = RoleClock(world.path)
    for _ in range(100):
        assert role.now() == T0
    assert role.reads == 1
    world.shift(seconds=1)
    assert [role.now(), role.now()] == [T0 + timedelta(seconds=1)] * 2 and role.reads == 2
    world.set(world.now())                                      # тот же момент — тоже запись
    assert role.now() == T0 + timedelta(seconds=1) and role.reads == 3


def test_a_moment_in_a_rule_based_zone_reaches_the_role_as_the_same_instant_and_local_time(tmp_path):
    from zoneinfo import ZoneInfo
    world = WorldClock(tmp_path / "now", start=T0.astimezone(ZoneInfo("Europe/Moscow")))
    role = RoleClock(world.path)
    at = (T0 + timedelta(hours=1)).astimezone(ZoneInfo("Asia/Yekaterinburg"))
    world.set(at)
    got = role.now()
    assert world.now() is at                                    # у мира момент — как его поставили
    assert got == at and got.utcoffset() == at.utcoffset()
    assert got.replace(tzinfo=None) == at.replace(tzinfo=None)  # местное время то же


WRITES = 100


def _writer(path: Path, conn: Connection) -> None:
    world = WorldClock(path)
    conn.send("ready")
    conn.recv()
    for _ in range(WRITES):
        world.shift(seconds=1)
    conn.send("done")


def test_reading_is_never_torn_by_a_write_from_another_process(tmp_path):
    path = tmp_path / "now"
    mine, theirs = _ctx.Pipe()
    child = _ctx.Process(target=_writer, args=(path, theirs))
    child.start()
    try:
        assert mine.recv() == "ready"
        role = RoleClock(path)
        mine.send("go")
        seen, done = [], False
        while not done or len(seen) < WRITES:
            done = done or mine.poll()
            seen.append(role.now())                             # обрывок строки — ошибка разбора здесь
    finally:
        child.join(JOIN_S)
    assert child.exitcode == 0
    assert seen == sorted(seen)
    assert all(T0 <= at <= T0 + timedelta(seconds=WRITES) for at in seen)
    assert seen[-1] == T0 + timedelta(seconds=WRITES)

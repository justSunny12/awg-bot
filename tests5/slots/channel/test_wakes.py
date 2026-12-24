"""Слушатель канала без шагов: поток приёма ждёт соединения без срока, закрытие слушателя будит его сразу и там, где
`shutdown` слушающего сокета `select` не будит (macOS); задача слушателя кончается по побудке задачи на остановку
(`Task.wake`) без своего потока-посредника; остановка с открытой сессией молчащего шлюза укладывается в срок, а до
неё ни поток приёма, ни поток сессии не просыпаются.

Ожидания считает подставной `select` (`tests5/wire/_selects.py`), а не часы теста.

Цена ошибки: пять потоков канала будят процесс сервера каждую секунду (432 000 пробуждений в сутки); остановка
агента ждёт шага приёма на каждом слушателе.
"""
from __future__ import annotations

import socket
import threading

from awgbot.agent.kernel.sched import TASK_STOP_S
from awgbot.agent.slots.channel import transport
from tests5.wire._selects import Selects

from ._make import SESSION_THREAD, sessions_done, until

ACCEPTOR = "test-acceptor"
LIMIT_S = 5.0


class _NoShut(socket.socket):
    """Слушающий сокет, чей `shutdown` ничего не делает: так он ведёт себя на macOS."""

    def shutdown(self, how: int) -> None:
        return None


def test_an_accept_without_a_term_waits_once_and_the_close_of_the_listener_wakes_it(monkeypatch):
    sel = Selects(monkeypatch, ACCEPTOR)
    sock = _NoShut(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    sock.setblocking(False)
    lis = transport._TcpListener(sock)
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(lis.accept(None)), name=ACCEPTOR, daemon=True)
    t.start()
    try:
        assert until(lambda: sel.parked(ACCEPTOR)), f"приём без срока ждёт шагами: {sel.asked(ACCEPTOR)}"
        lis.close()
        t.join(LIMIT_S)
        assert not t.is_alive(), "закрытие слушателя не разбудило поток приёма"
        assert got == [None] and sel.asked(ACCEPTOR) == [None]
        wake = lis._wake
        assert wake._r.fileno() == -1 and wake._w.fileno() == -1, "пара побудки пережила слушатель"
        assert lis.accept(None) is None, "закрытый слушатель ждёт соединения"
    finally:
        lis.close()


def test_the_listener_task_ends_on_its_stop_wake_without_a_relay_thread(w):
    task = w.task()
    assert task.wake is not None, "задача слушателя не названа побудке на остановку"
    w.usable_slot(1)
    run = w.listen()
    assert not [t for t in threading.enumerate() if t.name == "slots-listen-stop"], "поток-посредник остановки жив"
    assert run.halt(LIMIT_S), "задача слушателя не кончилась по остановке и побудке"


def test_the_stop_with_an_open_session_of_a_silent_gateway_ends_in_time_and_nothing_wakes_before_it(make, monkeypatch):
    w = make(tcp=True)
    w.usable_slot(1)
    acceptor = f"slots-listen-{w.server_addr(1)}"
    sel = Selects(monkeypatch, acceptor, SESSION_THREAD)
    run = w.listen()
    w.session(1)                                       # шлюз открыл сессию и молчит
    assert until(lambda: sel.parked(acceptor) and sel.parked(SESSION_THREAD)), \
        f"в простое канал ждёт шагами: приём {sel.asked(acceptor)}, сессия {sel.asked(SESSION_THREAD)[-3:]}"
    assert run.halt(TASK_STOP_S), "остановка с открытой сессией не уложилась в срок"
    assert sessions_done(LIMIT_S), "поток сессии пережил остановку"
    assert sel.asked(acceptor)[-1] is None and sel.asked(SESSION_THREAD)[-1] is None, \
        "поток канала проснулся до остановки"

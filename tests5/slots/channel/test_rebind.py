"""Слушатель канала на тот же адрес встаёт сразу после снятия прежнего (настоящие TCP-сокеты на петле).

Слот сняли и тут же выдали снова на тот же номер: прежний слушатель адреса линка закрыт, новый привязывается на тот же
адрес:порт. Поток приёма прежнего слушателя в это время сидит в `select` по его сокету — на Linux ядро держит сокет
в LISTEN, пока `select` не вернётся, — а принятые им соединения (живые или в TIME_WAIT после закрытия сессий) держат
адрес:порт. Новый слушатель должен встать с первой привязки: повтора нет до следующей сверки состава, а шлюз тем
временем растит паузы между попытками.

Цена ошибки: канал слота, выданного снова, молчит до чужой побудки сверки, код сопряжения доходит до шлюза с
задержкой в минуту и больше.

Поток приёма «в `select`» тест узнаёт по его кадру (стоит на строке `select` в `accept` слушателя), а не по
часам. Закрытие без `shutdown` детерминированно ловят первые два теста (транспорт напрямую); на macOS сам `close`
освобождает адрес и под `select`, так что различают они его только на Linux (стенд ВМ), а соединения, держащие
адрес без `SO_REUSEADDR`, — везде. Третий тест проверяет цепочку задачи слушателя «снят — выдан снова — встал».
Соединение, принятое прежним слушателем в окне его снятия, сессией не становится — закрывается.
"""
from __future__ import annotations

import inspect
import socket
import sys
import threading
from typing import Iterator

import pytest

from awgbot.agent.slots.channel import transport
from tests5.slots import _pipe
from awgbot.agent.slots.channel.transport import Listener, Tcp
from awgbot.agent.wire.sockconn import SockConn

from ._make import free_port, listening, until

ADDR = "127.0.0.1"
ACCEPT_WAIT_S = 30.0                    # шаг приёма теста: поток заведомо в `select`, пока его не разбудят
_SELECT_LINE = next(i for i, ln in enumerate(inspect.getsourcelines(transport._TcpListener.accept)[0])
                    if "select.select" in ln) + inspect.getsourcelines(transport._TcpListener.accept)[1]


def _in_select(th: threading.Thread) -> bool:
    frame = sys._current_frames().get(th.ident or -1)
    while frame is not None:
        if frame.f_code is transport._TcpListener.accept.__code__:
            return frame.f_lineno == _SELECT_LINE
        frame = frame.f_back
    return False


class _Acceptor:
    """Поток приёма, как у слушателя канала: `accept` по слушателю шагами, пока его не закроют."""

    def __init__(self, lis: Listener) -> None:
        self.lis = lis
        self.got: list[object] = []
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="test-accept", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            while not self.done.is_set():
                conn = self.lis.accept(ACCEPT_WAIT_S)
                if conn is not None:
                    self.got.append(conn)
        except OSError:
            pass

    def blocked(self) -> bool:
        return bool(until(lambda: _in_select(self.thread)))


@pytest.fixture
def opened() -> Iterator[list[object]]:
    """Сокеты и слушатели теста — закрываются на выходе."""
    held: list[object] = []
    yield held
    for one in held:
        close = getattr(one, "close", None)
        if close is not None:
            try:
                close()
            except OSError:
                pass


def _rebind(opened: list[object], *, session: bool) -> None:
    port = free_port()
    first = Tcp().listen(ADDR, port)
    opened.append(first)
    acc = _Acceptor(first)
    if session:
        gw = socket.create_connection((ADDR, port), timeout=5)
        opened.append(gw)
        assert until(lambda: bool(acc.got)), "прежний слушатель не принял соединение"
        opened.extend(acc.got)
    assert acc.blocked(), "поток приёма не дошёл до ожидания соединения"
    acc.done.set()                                     # поток выйдет, как только `select` вернётся
    first.close()
    second = Tcp().listen(ADDR, port)                  # с первой привязки: OSError здесь — провал
    opened.append(second)
    assert listening(ADDR, port)
    if session:                                        # закрытие слушателя принятую сессию не трогает
        gw.sendall(b"alive\n")
        got = acc.got[0]
        assert isinstance(got, SockConn)
        assert got.readline(64, 5) == b"alive\n", "принятая прежним слушателем сессия оборвалась"
    gw2 = socket.create_connection((ADDR, port), timeout=5)
    opened.append(gw2)
    conn = second.accept(5)
    assert conn is not None, "новый слушатель не принимает соединений"
    opened.append(conn)


def test_a_listener_on_the_same_address_binds_at_once_while_the_old_one_waits_in_select(opened):
    _rebind(opened, session=False)


def test_a_listener_on_the_same_address_binds_at_once_while_an_accepted_session_lives(opened):
    _rebind(opened, session=True)


def test_a_slot_issued_again_right_after_removal_gets_its_listener_on_the_first_bind(make, monkeypatch):
    """Через задачу слушателя: сессия слота 1 открыта через его слушатель, слот снят — слушатель снят, сессия
    закрыта; слот выдан снова на тот же номер — слушатель встаёт по той же побудке, без отказа привязки."""
    tries: list[tuple[str, int, bool]] = []
    real = Tcp.listen

    def spy(self: Tcp, addr: str, port: int) -> Listener:
        try:
            lis = real(self, addr, port)
        except OSError:
            tries.append((addr, port, False))
            raise
        tries.append((addr, port, True))
        return lis

    monkeypatch.setattr(Tcp, "listen", spy)
    w = make(tcp=True)
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    key, chan = (w.server_addr(1), w.port), w.built.api._ctx.parts.channel
    accepting = [t for t in threading.enumerate() if t.name == f"slots-listen-{key[0]}"]
    assert len(accepting) == 1 and until(lambda: _in_select(accepting[0])), "поток приёма не ждёт соединения"
    with w.admin_acts():
        w.slots.remove(1)
    assert until(lambda: key not in chan.listening()), "слушатель снятого слота остался"
    assert conn.closed(), "сессия снятого слота жива"
    w.usable_slot(1)
    assert until(lambda: key in chan.listening()), f"слушатель слота, выданного снова, не встал: {tries}"
    assert [t for t in tries if t[:2] == key] == [(*key, True), (*key, True)], tries
    w.session(1)


def test_a_connection_accepted_while_its_listener_is_being_removed_is_closed(w, monkeypatch):
    """Шлюз пришёл, а слушатель его адреса как раз снимают (слот сняли и выдали снова на тот же номер): соединение,
    которое прежний слушатель успел отдать, закрывается, а не уходит в сессию нового слота через снятый слушатель
    мимо сверки, закрывшей его сессии."""
    key = (w.server_addr(1), w.port)
    chan = w.built.api._ctx.parts.channel
    taken, reissued = threading.Event(), threading.Event()
    real = _pipe._Listener.accept

    def held(self: _pipe._Listener, timeout_s: float) -> object:
        got = real(self, timeout_s)
        if got is not None and self.key == key and not taken.is_set():
            taken.set()                                # отдать соединение — когда слот уже выдан снова
            assert reissued.wait(_pipe.WAIT_S)
        return got

    monkeypatch.setattr(_pipe._Listener, "accept", held)
    w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    assert taken.wait(5), "слушатель не взял соединение"
    with w.admin_acts():
        w.slots.remove(1)
    assert until(lambda: key not in chan.listening()), "слушатель снятого слота остался"
    w.usable_slot(1)
    assert until(lambda: key in chan.listening()), "слушатель слота, выданного снова, не встал"
    reissued.set()
    assert conn.closed(), "соединение, принятое снятым слушателем, осталось открытым"

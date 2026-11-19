"""Долгая задача `reserve.pair_link`: клиент переподключается своим шагом (до `RECONNECT_S` со сдвигом ± 40 %), не
крутится без паузы, повторяет и после `need_release`; задача возвращается по остановке."""
from __future__ import annotations

import time

from awgbot.agent.wire.pair import words

from ._make import QUIET_S


def test_a_refused_dial_is_retried_within_the_longest_step_and_not_in_a_loop(acceptor):
    """Цена ошибки: клиент крутит наборы без паузы (нагрузка и журнал) либо больше не стучится — пара глохнет."""
    acceptor.net.refuse(1)
    acceptor.run()
    assert acceptor.net.wait_dials(1)
    time.sleep(QUIET_S)                                   # настоящее время идёт, подставное — нет
    assert len(acceptor.net.dials) == 1, "клиент набирает снова без паузы"
    assert acceptor.redial(2), "клиент не повторил набор за самый длинный шаг"


def test_after_need_release_the_client_dials_again_by_its_own_step(acceptor):
    """Цена ошибки: после обновления отстающего сервера клиент так и не стучится — пара не сходится без перезапуска."""
    acceptor.run()
    peer, side = acceptor.connect()
    side.take(peer.line())
    peer.send(side.first(words.NeedRelease(need="5.1.0", line="5.1.0")))
    assert peer.wait_closed()
    assert acceptor.redial(2), "после need_release клиент не повторил подключение"
    acceptor.open()                                       # вторая сторона обновилась: одна линия
    assert acceptor.view().line_peer == ""


def test_the_task_returns_on_stop(inviter):
    """Цена ошибки: остановка агента ждёт задачу до срока и бросает её — сокет остаётся у умершего процесса."""
    r = inviter.run()
    inviter.open()
    assert r.halt(), "задача не вернулась по остановке"
    assert r.error is None, f"задача упала: {r.error!r}"


def test_the_client_task_returns_on_stop_while_waiting_to_dial(acceptor):
    """Цена ошибки: клиент в паузе переподключения не слышит остановку — служба агента останавливается по сроку."""
    acceptor.net.refuse(1)
    r = acceptor.run()
    assert acceptor.net.wait_dials(1)
    assert r.halt()
    assert r.error is None

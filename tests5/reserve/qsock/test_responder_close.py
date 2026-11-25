"""Ответчик кворума: `close()` посреди оборота из другого потока, замок памяти, что идёт в журнал о сбое.

Цена ошибки: закрытие, пришедшее посреди открытия, оставляет ответчик с сокетом, которого он не считает открытым, либо
без сокета, который он считает открытым, — пробы остаются без ответа до перезапуска; сосед, званный под замком памяти,
вешает и оборот, и того, кто закрывает; текст исключения уносит в журнал чужие данные.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum.sock_model import PLAN_S
from awgbot.agent.wire.quorum.addrs import node_addr

from ._make import LOGGER, codes, host_refused, lines, make

SOCKET = ("dgram.adopt", "dgram.close")


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _during(rig: Any, what: str, action: Callable[[], None]) -> None:
    """Что делает мир в миг первого вызова соседа `what` (до его исхода)."""
    if what == "host.socket":
        def fire() -> None:
            rig.on_socket = None
            action()
        rig.on_socket = fire
        return
    note = rig._note
    done: list[str] = []

    def spy(called: str, /, **args: Any) -> None:
        if called == what and not done:
            done.append(called)
            action()
        note(called, **args)

    rig._note = spy


def test_close_drops_the_retry_term_of_a_refusal(caplog):
    """Цена ошибки: перезапущенная задача ждёт срока повтора, назначенного отказом до остановки."""
    rig = make()
    rig.breaks("host.socket", host_refused())
    rig.turn()
    rig.responder.close()
    rig.mends("host.socket")
    rig.turn()
    assert rig.count("host.socket") == 2, "после close срока повтора нет"
    assert codes(caplog) == ["resp_sock", "resp_open"]


def test_close_while_the_host_opens_the_socket_leaves_none_behind(caplog):
    """Цена ошибки: сокет, открытый поверх закрытия, остаётся жить после остановки задачи и держит порт."""
    rig = make()
    _during(rig, "host.socket", rig.responder.close)
    rig.probe("a1")
    rig.turn()
    assert rig.names(*SOCKET) == ["dgram.close", "dgram.adopt", "dgram.close"], "принятый после close сокет закрыт"
    assert rig.count("lead.probe_in") == 0 and codes(caplog) == [], "открытым такой сокет не считается"
    rig.turn()
    assert rig.count("host.socket") == 2 and codes(caplog) == ["resp_open"], "следующий оборот открывает сразу"
    p = rig.probe("a1", 2)
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": p}] and len(rig.sent()) == 1


def test_close_while_the_host_refuses_leaves_no_retry_term():
    """Цена ошибки: отказ открытия, начатого до close, назначает срок повтора новому запуску."""
    rig = make()
    rig.breaks("host.socket", host_refused())
    _during(rig, "host.socket", rig.responder.close)
    rig.turn()
    rig.mends("host.socket")
    rig.turn()
    assert rig.count("host.socket") == 2


def _after(rig: Any, what: str, action: Callable[[], None]) -> None:
    """Что делает мир сразу за первым вызовом соседа `what` (после его исхода)."""
    note = rig._note
    done: list[str] = []

    def spy(called: str, /, **args: Any) -> None:
        note(called, **args)
        if called == what and not done:
            done.append(called)
            action()

    rig._note = spy


def test_turn_that_opens_right_after_the_seam_is_closed_leaves_no_second_socket():
    """Цена ошибки: сокет, открытый оборотом сразу за закрытием шва, остаётся в шве неучтённым и держит порт —
    новое открытие на тот же адрес и порт срывается."""
    rig = make()
    rig.turn()
    # оборот своего потока прошёл целиком между закрытием шва и вторым снятием памяти в close()
    _after(rig, "dgram.close", rig.turn)
    rig.responder.close()
    assert rig.names(*SOCKET) == ["dgram.adopt", "dgram.close", "dgram.adopt"]
    p = rig.probe("a1")
    rig.turn()
    assert rig.names(*SOCKET)[3:] == ["dgram.close", "dgram.adopt"], "оставшийся в шве сокет закрыт до нового открытия"
    assert rig.args("lead.probe_in") == [{"p": p}] and len(rig.sent()) == 1


def test_close_without_a_race_closes_the_seam_once_and_the_next_open_does_not_close_again():
    """Цена ошибки: страховка от гонки закрывает шов лишний раз при обычной остановке."""
    rig = make()
    rig.turn()
    rig.responder.close()
    rig.turn()
    assert rig.names(*SOCKET) == ["dgram.adopt", "dgram.close", "dgram.adopt"]


def test_close_overtaken_by_a_turn_does_not_leave_the_responder_deaf():
    """Цена ошибки: ответчик считает сокет открытым, шов его уже закрыл — пробы без ответа, лидер теряет кворум."""
    rig = make()
    rig.turn()
    # оборот своего потока прошёл целиком между снятием памяти в close() и закрытием шва
    _during(rig, "dgram.close", rig.turn)
    rig.responder.close()
    assert rig.names(*SOCKET)[-2:] == ["dgram.adopt", "dgram.close"], "закрытие шва пришло после нового открытия"
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.names(*SOCKET)[-1] == "dgram.adopt", "шов без сокета, а ответчик считает его открытым"


@pytest.mark.parametrize("what", ["lead.st_part", "peers.ifaces", "host.socket", "dgram.adopt", "ifindex", "dgram.recv",
                                  "lead.probe_in", "dgram.send"])
def test_no_neighbour_is_called_under_the_memory_lock(what):
    """Цена ошибки: медленный сосед (база, служба хоста, ожидание на сокете) держит замок, и остановка виснет."""
    rig = make()
    rig.probe("a1")
    hung: list[bool] = []

    def close_from_another_thread() -> None:
        thread = threading.Thread(target=rig.responder.close, daemon=True)
        thread.start()
        thread.join(2)
        hung.append(thread.is_alive())

    _during(rig, what, close_from_another_thread)
    rig.turn()
    assert hung == [False], "close() из другого потока прошёл, пока сосед отвечал"
    rig.responder.close()
    p = rig.probe("a1", 2)
    rig.turn()
    rig.turn()
    assert {"p": p} in rig.args("lead.probe_in"), "после закрытия посреди оборота ответчик снова отвечает"


@pytest.mark.parametrize("what, code", [("lead.st_part", "resp_plan"), ("peers.ifaces", "resp_plan"),
                                        ("host.socket", "resp_sock"), ("dgram.adopt", "resp_sock"),
                                        ("lead.probe_in", "resp_probe"), ("dgram.send", "resp_send")])
def test_journal_names_a_failure_by_its_type_not_by_its_text(caplog, what, code):
    """Цена ошибки: текст исключения соседа (строка базы, ответ системы) попадает в журнал как есть."""
    rig = make()
    rig.breaks(what, RuntimeError("DUMMY text of the failure"))
    rig.probe("a1")
    rig.turn()
    assert lines(caplog, code) == [(code, "RuntimeError")]
    assert not [r for r in caplog.records if "DUMMY" in r.getMessage()]


def test_journal_carries_no_datagram(caplog):
    """Цена ошибки: содержимое чужой датаграммы пишется в журнал."""
    rig = make()
    rig.push(b"DUMMY garbage", node_addr("a", "a1"))
    rig.turn()
    rig.probe("a1", ip=node_addr("a", "a2"))
    rig.turn()
    rig.breaks("lead.probe_in", RuntimeError("DUMMY"))
    p = rig.probe("a1", 77)
    rig.turn()
    assert codes(caplog) == ["resp_open", "resp_src", "resp_probe"]
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "DUMMY" not in said and p.encode().decode("ascii") not in said

"""Ответчик клона: сокет открывает свой шов на втором адресе клона линии; под ним — настоящая сторона гостя.

Цена ошибки: голосующие линии не слышат клон и считают лидера пропавшим; гость отвечает не на том адресе либо держит
сокет после того, как хозяин снял состав.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.sock_model import PLAN_S, POLL_S, RESP_SOCK_RETRY_S
from awgbot.agent.wire.quorum.addrs import node_addr, responder_addr
from tests5.reserve.qsock._make import PORT, reply_to

from ._make import LOGGER, SRC_PORT, build, codes, lines, resp

CLONE_A = responder_addr("a", clone=True)
CLONE_B = responder_addr("b", clone=True)


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


# ── ответчик со швом над подставной стороной лидера ──────────────────────────
def test_the_plan_opens_the_socket_by_the_seam_on_the_clone_address(caplog):
    """Цена ошибки: гость ждёт сокет от службы хоста, которой у него нет, и не отвечает никому."""
    rig, spy = resp()
    rig.turn()
    assert spy.calls == [(CLONE_A, PORT)]
    assert rig.args("dgram.adopt") == [{"fd": spy.fds[0]}]
    assert codes(caplog) == ["resp_open"]
    assert rig.count("ifindex") == 0 and rig.count("peers.ifaces") == 0 and rig.count("host.socket") == 0


def test_the_other_line_listens_on_its_own_clone_address():
    """Цена ошибки: клон линии `b` слушает адрес линии `a`, и пробы его не находят."""
    rig, spy = resp(line="b")
    rig.turn()
    assert spy.calls == [(CLONE_B, PORT)] and CLONE_B != CLONE_A


@pytest.mark.parametrize("gone", ["none", "inactive"])
def test_without_a_wanted_socket_the_seam_is_not_called(gone):
    """Цена ошибки: гость без состава открывает сокет и отвечает голосующим от имени линии, которой не знает."""
    rig, spy = resp()
    rig.unpair() if gone == "none" else rig.pair(active=False)
    rig.turn()
    assert spy.calls == [] and rig.count("dgram.recv") == 1 and rig.count("dgram.adopt") == 0


@pytest.mark.parametrize("gone", ["none", "inactive"])
def test_the_open_socket_is_closed_when_it_is_wanted_no_more(gone, caplog):
    """Цена ошибки: сокет ответчика переживает снятый состав."""
    rig, spy = resp()
    rig.turn()
    rig.unpair() if gone == "none" else rig.pair(active=False)
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("dgram.close") == 1 and len(spy.calls) == 1
    assert codes(caplog) == ["resp_open", "resp_closed"]


def test_a_new_port_reopens_the_socket_by_the_same_turn(caplog):
    """Цена ошибки: после смены порта ответчик слушает прежний, а голосующие зовут новый."""
    rig, spy = resp()
    rig.turn()
    rig.pair(port=PORT + 1)
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("dgram.close") == 1 and spy.calls == [(CLONE_A, PORT), (CLONE_A, PORT + 1)]
    assert codes(caplog) == ["resp_open", "resp_closed", "resp_open"]


def test_a_failed_plan_read_keeps_the_open_socket_serving():
    """Цена ошибки: «не узнать» принято за «ответчик не нужен», и сокет закрыт посреди голосования."""
    rig, spy = resp()
    rig.turn()
    rig.breaks("lead.st_part")
    rig.shift(PLAN_S)
    p = rig.probe("a")
    rig.turn()
    assert rig.count("dgram.close") == 0 and len(spy.calls) == 1
    assert rig.args("lead.probe_in") == [{"p": p}] and len(rig.sent()) == 1


@pytest.mark.parametrize("step", ["opener", "adopt"])
def test_a_refused_socket_is_retried_by_the_term_and_named_once(step, caplog):
    """Цена ошибки: отказ открытия роняет оборот либо повторяется каждым оборотом и заливает журнал."""
    rig, spy = resp()
    if step == "opener":
        spy.fail = OSError("DUMMY")
    else:
        rig.breaks("dgram.adopt", OSError("DUMMY"))
    rig.turn()
    assert codes(caplog) == ["resp_sock"] and rig.count("dgram.recv") == 1 and len(spy.calls) == 1
    rig.shift(RESP_SOCK_RETRY_S - 1)
    rig.turn()
    assert len(spy.calls) == 1, "раньше срока повтора"
    rig.shift(1)
    rig.turn()
    assert len(spy.calls) == 2, "ровно в срок повтора"
    rig.shift(RESP_SOCK_RETRY_S)
    rig.turn()
    assert len(spy.calls) == 3 and codes(caplog) == ["resp_sock"], "три отказа — одна строка"
    spy.fail = None
    rig.mends("dgram.adopt")
    rig.shift(RESP_SOCK_RETRY_S)
    rig.turn()
    assert codes(caplog) == ["resp_sock", "resp_open"]


def test_a_probe_from_its_node_address_is_counted_and_answered():
    """Цена ошибки: голос узла не доходит до машины лидера либо ответ уходит не тому, кто спросил."""
    rig, _spy = resp()
    p = rig.probe("a")
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": p}]
    assert rig.sent() == [(reply_to(p).encode(), (node_addr("a", "a"), SRC_PORT))]


def test_a_probe_from_a_foreign_address_is_not_counted(caplog):
    """Цена ошибки: любой адрес туннеля голосует за узел линии."""
    rig, _spy = resp()
    rig.probe("a", ip="192.0.2.7")
    rig.turn()
    assert rig.count("lead.probe_in") == 0 and rig.sent() == []
    assert len(lines(caplog, "resp_src")) == 1


# ── сторона гостя под ответчиком ─────────────────────────────────────────────
def test_before_the_host_word_no_socket_is_opened(tmp_path):
    """Цена ошибки: гость без состава занимает адрес и порт ответчика."""
    rig = build(tmp_path)
    rig.turn()
    assert rig.opener.calls == [] and rig.net.count("dgram.recv") == 1


def test_the_host_word_opens_the_socket_on_the_clone_address_and_the_word_port(tmp_path, caplog):
    """Цена ошибки: ответчик клона слушает не тот порт, который хозяин назвал голосующим."""
    rig = build(tmp_path).word(port=PORT + 3)
    rig.turn()
    assert rig.opener.calls == [(CLONE_A, PORT + 3)]
    assert rig.net.args("dgram.adopt") == [{"fd": rig.opener.fds[0]}] and "resp_open" in codes(caplog)


def test_a_word_without_a_line_closes_the_socket(tmp_path, caplog):
    """Цена ошибки: гость, у которого состав снят, продолжает отвечать голосующим."""
    rig = build(tmp_path).word()
    rig.turn()
    rig.word(None)
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.net.count("dgram.close") == 1 and codes(caplog).count("resp_closed") == 1
    assert len(rig.opener.calls) == 1


def test_a_new_word_with_another_port_reopens_the_socket(tmp_path):
    """Цена ошибки: после нового слова хозяина гость слушает прежний порт."""
    rig = build(tmp_path).word()
    rig.turn()
    rig.word(port=PORT + 1)
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.opener.calls == [(CLONE_A, PORT), (CLONE_A, PORT + 1)] and rig.net.count("dgram.close") == 1


def test_a_probe_of_a_voter_gets_the_reply_of_the_machine(tmp_path):
    """Цена ошибки: голосующий не узнаёт роли клона и счёта — линия считает лидера пропавшим."""
    rig = build(tmp_path, epoch=0).word()
    p = rig.probe("a")
    rig.turn()
    ((reply, to),) = rig.replies()
    assert reply is not None and (reply.r, reply.y, reply.v, reply.s, reply.e) == ("fenced", 1, 3, p.s, 0)
    assert to == (node_addr("a", "a"), SRC_PORT)


def test_a_probe_of_the_leader_node_gets_no_reply(tmp_path, caplog):
    """Цена ошибки: сервер, чей клон и есть лидер, голосует сам за себя."""
    rig = build(tmp_path, epoch=0).word()
    rig.probe("b")
    rig.turn()
    assert rig.replies() == [] and "resp_src" not in codes(caplog)


def test_a_higher_epoch_is_adopted_and_told_back(tmp_path):
    """Цена ошибки: голосующий с новой эпохой получает ответ под прежней и считает клон отставшим навсегда."""
    rig = build(tmp_path, epoch=0).lead()
    rig.probe("a1", e=3)
    rig.turn()
    ((reply, _to),) = rig.replies()
    adopted = rig.data().adopted
    assert reply is not None and reply.e == 3 and adopted is not None and adopted.e == 3


def test_a_failed_role_write_gives_no_reply_and_the_next_probe_is_served(tmp_path, caplog):
    """Цена ошибки: отказ писателя роли роняет оборот, и ответчик молчит до перезапуска."""
    rig = build(tmp_path, epoch=0).lead()
    rig.role_fail = True
    rig.probe("a1", e=3)
    rig.turn()
    assert rig.replies() == [] and codes(caplog).count("resp_probe") == 1
    rig.role_fail = False
    rig.probe("a1", e=3)
    rig.turn()
    ((reply, _to),) = rig.replies()
    assert reply is not None and reply.e == 3


def test_a_failed_receive_is_named_and_the_next_turn_serves(tmp_path, caplog):
    """Цена ошибки: сбой приёма датаграммы останавливает долгую задачу."""
    rig = build(tmp_path, epoch=0).word()
    rig.net.breaks("dgram.recv")
    rig.turn()
    assert codes(caplog).count("sock_turn") == 1 and rig.stop.waits == [POLL_S]
    rig.net.mends("dgram.recv")
    rig.probe("a")
    rig.turn()
    assert len(rig.replies()) == 1 and codes(caplog).count("sock_turn") == 1

"""Ответчик кворума: проба голосующего — машине лидера, ответ — источнику; что пробой не считается.

Цена ошибки: проба с чужого адреса засчитана голосом узла, которого нет на связи; мусор или проба чужой линии доходят
до машины лидера; сбой машины или отправки роняет оборот, и следующие пробы остаются без ответа.
"""
from __future__ import annotations

import json
import logging
import os
import socket

import pytest

from awgbot.agent.reserve.quorum.dgram import HostDgram
from awgbot.agent.reserve.quorum.sock_model import SRC_TOLD_MAX
from awgbot.agent.wire.quorum.addrs import node_addr
from awgbot.agent.wire.quorum.probe import MAX_DGRAM, Probe

from ._make import LOGGER, SRC_PORT, codes, lines, make, reply_to

LOOP = "127.0.0.1"
A1 = node_addr("a", "a1")
A2 = node_addr("a", "a2")
OUTSIDE = "192.0.2.7"


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _good(s: int = 1) -> bytes:
    return Probe("a", 1, "a1", 0, "see", s).encode()


def _other_form() -> bytes:
    body = json.loads(_good())
    body["q"] = body["q"] - 1
    return json.dumps(body, separators=(",", ":")).encode("ascii")


def test_probe_from_its_node_address_is_counted_and_answered(caplog):
    """Цена ошибки: голосующий не получает ответа и перестаёт видеть живого лидера."""
    rig = make()
    p = rig.probe("a1", 7)
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": p}]
    assert rig.sent() == [(reply_to(p).encode(), (A1, SRC_PORT))]
    assert codes(caplog) == ["resp_open"]


@pytest.mark.parametrize("data, ip, told", [
    (b"\x00\xff{", A1, False),
    (_good() + b" " * MAX_DGRAM, A1, False),
    (_other_form(), A1, False),
    (Probe("b", 1, "b1", 0, "see", 1).encode(), node_addr("b", "b1"), False),
    (_good(), A2, True),
    (_good(), OUTSIDE, True),
], ids=["garbage", "too_long", "other_form", "other_line", "other_node_addr", "outside_block"])
def test_what_is_not_a_probe_of_this_line_reaches_nobody(caplog, data, ip, told):
    """Цена ошибки: машина лидера считает голос по датаграмме, которую узел не посылал."""
    rig = make()
    rig.push(data, ip)
    rig.turn()
    assert rig.count("lead.probe_in") == 0 and rig.count("dgram.send") == 0
    assert codes(caplog) == ["resp_open"] + (["resp_src"] if told else [])


def test_foreign_source_is_told_once_per_node_and_address(caplog):
    """Цена ошибки: одна неверная запись зонда пишет строку журнала на каждую пробу."""
    rig = make()
    for s in range(3):
        rig.probe("a1", s + 1, ip=A2)
        rig.turn()
    assert [line[1:] for line in lines(caplog, "resp_src")] == [("a1", A2)]
    rig.probe("a1", 4, ip=OUTSIDE)
    rig.turn()
    rig.probe("a2", 5, ip=A1)
    rig.turn()
    assert [line[1:] for line in lines(caplog, "resp_src")] == [("a1", A2), ("a1", "foreign"), ("a2", A1)]
    assert rig.count("lead.probe_in") == 0


def test_source_inside_the_probe_block_is_named_in_the_journal(caplog):
    """Цена ошибки: неверная запись зонда видна в журнале, а какой адрес перепутан — нет."""
    rig = make()
    rig.probe("a1", ip=A2)
    rig.turn()
    assert lines(caplog, "resp_src") == [("resp_src", "a1", A2)]
    assert A2 in " ".join(r.getMessage() for r in caplog.records)


def test_source_outside_the_probe_block_is_not_written_to_the_journal(caplog):
    """Цена ошибки: адрес туннеля пользователя, с которого пришла проба, остаётся в журнале."""
    rig = make()
    for s, ip in enumerate([OUTSIDE, "192.0.2.8", OUTSIDE]):
        rig.probe("a1", s + 1, ip=ip)
        rig.turn()
    assert lines(caplog, "resp_src") == [("resp_src", "a1", "foreign")] * 2, "память — по настоящему адресу"
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "foreign" in said and "192.0.2." not in said
    assert rig.count("lead.probe_in") == 0


def test_memory_of_foreign_sources_is_bounded(caplog):
    """Цена ошибки: поток проб с перебором адресов растит память процесса без предела."""
    rig = make()
    for k in range(SRC_TOLD_MAX):
        rig.probe("a1", ip=f"192.0.2.{k + 1}")
        rig.turn()
    rig.probe("a1", ip="192.0.2.1")
    rig.turn()
    assert len(lines(caplog, "resp_src")) == SRC_TOLD_MAX, "пара в памяти — строки нет"
    rig.probe("a1", ip="198.51.100.1")
    rig.turn()
    rig.probe("a1", ip="192.0.2.1")
    rig.turn()
    assert len(lines(caplog, "resp_src")) == SRC_TOLD_MAX + 2, "память очищена — пара названа снова"


def test_no_reply_goes_out_when_the_machine_gives_none(caplog):
    """Цена ошибки: ответчик отвечает на пробу, которую машина лидера велела не замечать."""
    rig = make()
    rig.reply = lambda p: None
    rig.probe("a1")
    rig.turn()
    assert rig.count("lead.probe_in") == 1 and rig.count("dgram.send") == 0
    assert codes(caplog) == ["resp_open"]


def test_machine_failure_costs_one_probe_and_is_told_once_per_episode(caplog):
    """Цена ошибки: отказ базы на одной пробе останавливает ответчик до перезапуска."""
    rig = make()
    rig.breaks("lead.probe_in")
    for s in range(3):
        rig.probe("a1", s + 1)
        rig.turn()
    assert rig.count("dgram.send") == 0 and len(lines(caplog, "resp_probe")) == 1
    rig.mends("lead.probe_in")
    p = rig.probe("a1", 4)
    rig.turn()
    assert rig.sent() == [(reply_to(p).encode(), (A1, SRC_PORT))]
    rig.breaks("lead.probe_in")
    rig.probe("a1", 5)
    rig.turn()
    assert len(lines(caplog, "resp_probe")) == 2


@pytest.mark.parametrize("how", ["false", "raises"])
def test_unsent_reply_is_told_once_per_episode(caplog, how):
    """Цена ошибки: ответ не ушёл из сокета, а в журнале — тишина либо строка на каждую пробу."""
    rig = make()

    def spoil(on: bool) -> None:
        if how == "false":
            rig.send_out = not on
        elif on:
            rig.breaks("dgram.send", OSError("DUMMY"))
        else:
            rig.mends("dgram.send")

    spoil(True)
    for s in range(3):
        rig.probe("a1", s + 1)
        rig.turn()
    assert rig.count("dgram.send") == 3 and len(lines(caplog, "resp_send")) == 1
    spoil(False)
    rig.probe("a1", 4)
    rig.turn()
    assert rig.count("dgram.send") == 4 and len(lines(caplog, "resp_send")) == 1
    spoil(True)
    rig.probe("a1", 5)
    rig.turn()
    assert len(lines(caplog, "resp_send")) == 2


def test_one_datagram_is_served_per_turn():
    """Цена ошибки: поток проб не даёт обороту дойти до срока машины лидера."""
    rig = make()
    first, second = rig.probe("a1", 1), rig.probe("a2", 2)
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": first}] and len(rig.sent()) == 1
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": first}, {"p": second}]
    assert rig.sent()[1] == (reply_to(second).encode(), (A2, SRC_PORT))


def test_close_drops_the_socket_silently_and_the_next_turn_opens_at_once(caplog):
    """Цена ошибки: после остановки задачи сокет остаётся открытым либо новый запуск ждёт срока плана."""
    rig = make()
    rig.turn()
    rig.responder.close()
    assert rig.count("dgram.close") == 1 and codes(caplog) == ["resp_open"]
    rig.probe("a1")
    rig.pair(active=False)
    rig.turn()
    assert rig.count("lead.st_part") == 2, "план перечитан без срока"
    assert rig.count("host.socket") == 1 and rig.count("lead.probe_in") == 0
    rig.responder.close()
    rig.pair()
    rig.turn()
    assert rig.count("host.socket") == 2 and rig.nets == 1


def test_real_socket_ignores_a_probe_from_loopback_and_close_frees_the_port(caplog):
    """Цена ошибки: закрытый ответчик держит порт, и новый запуск задачи его не откроет."""
    held = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    held.bind((LOOP, 0))
    port = held.getsockname()[1]
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind((LOOP, 0))
    peer.settimeout(0.2)
    rig = make(dgram=HostDgram())
    rig.fd_of = lambda: os.dup(held.fileno())
    try:
        rig.turn(0.0)
        held.close()                                     # копия дескриптора — у шва: сокет жив
        assert codes(caplog) == ["resp_open"]
        peer.sendto(_good(), (LOOP, port))
        rig.turn(2.0)
        with pytest.raises(socket.timeout):
            peer.recvfrom(MAX_DGRAM)
        assert len(lines(caplog, "resp_src")) == 1 and rig.count("lead.probe_in") == 0
        busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            with pytest.raises(OSError):
                busy.bind((LOOP, port))
        finally:
            busy.close()
        rig.responder.close()
        again = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            again.bind((LOOP, port))
        finally:
            again.close()
    finally:
        rig.responder.close()
        peer.close()
        held.close()

"""Ответчик кворума: план (линия, включён ли, порт, интерфейс), сокет по нему, пересозданный интерфейс, отказ открытия.

Цена ошибки: сокет ответчика стоит на прежнем порту или мёртвом интерфейсе — голосующие теряют лидера из виду, и он
лишается кворума при живой сети; сорвавшееся чтение плана закрывает годный сокет; отказ службы хоста крутит её
вызовы каждым оборотом.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.sock_model import PLAN_S, RESP_SOCK_RETRY_S
from awgbot.agent.wire.quorum.addrs import responder_addr

from ._make import IFACE, LOGGER, PORT, codes, host_refused, lines, make

REOPEN = ["dgram.close", "host.socket", "dgram.adopt"]


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _unwant(rig, how: str) -> None:
    if how == "unpaired":
        rig.unpair()
    elif how == "off":
        rig.pair(active=False)
    else:
        rig.iface = None


def test_first_turn_reads_the_plan_and_opens_the_socket(caplog):
    """Цена ошибки: ответчик ждёт первого срока плана, и после запуска голосующие секунды не слышат лидера."""
    rig = make()
    rig.turn()
    assert rig.count("lead.st_part") == 1 and rig.count("peers.ifaces") == 1
    assert rig.args("host.socket") == [dict(purpose="quo_responder", addr=responder_addr("a"), port=PORT, iface=IFACE)]
    assert rig.args("dgram.adopt") == [{"fd": rig.fds[0]}]
    assert codes(caplog) == ["resp_open"]
    assert lines(caplog, "resp_open")[0][1:] == ("a", PORT, IFACE)
    assert rig.waits() == [1.0]
    rig.turn()
    assert rig.nets == 1 and rig.count("host.socket") == 1, "шов один, сокет открыт один раз"


def test_line_b_opens_its_own_responder_address():
    """Цена ошибки: сервер линии `b` садится на адрес ответчика линии `a`, и его пробы уходят в никуда."""
    rig = make(line="b")
    rig.turn()
    assert rig.args("host.socket") == [dict(purpose="quo_responder", addr=responder_addr("b"), port=PORT, iface=IFACE)]


def test_plan_is_reread_not_more_often_than_its_step():
    """Цена ошибки: каждая датаграмма открывает транзакцию чтения состояния."""
    rig = make()
    rig.turn()
    rig.shift(PLAN_S - 0.5)
    rig.turn()
    assert rig.count("lead.st_part") == 1 and rig.count("peers.ifaces") == 1
    rig.shift(0.5)
    rig.turn()
    assert rig.count("lead.st_part") == 2 and rig.count("peers.ifaces") == 2


@pytest.mark.parametrize("how", ["unpaired", "off", "no_iface"])
def test_no_socket_is_asked_when_the_responder_is_not_wanted(caplog, how):
    """Цена ошибки: без пары или с выключенным кворумом сервер держит сокет, на который нечем отвечать."""
    rig = make()
    _unwant(rig, how)
    rig.turn()
    assert rig.count("host.socket") == 0 and rig.waits() == [1.0]
    assert codes(caplog) == []


@pytest.mark.parametrize("how", ["unpaired", "off", "no_iface"])
def test_open_socket_is_closed_when_the_responder_is_no_longer_wanted(caplog, how):
    """Цена ошибки: после разрыва пары сокет ответчика остаётся висеть на адресе блока зондов."""
    rig = make()
    rig.turn()
    _unwant(rig, how)
    rig.shift(PLAN_S)
    rig.mark()
    rig.turn()
    assert rig.count("dgram.close") == 1 and rig.count("host.socket") == 0
    assert codes(caplog) == ["resp_open", "resp_closed"]
    rig.probe("a1")
    rig.turn()
    assert rig.count("lead.probe_in") == 0, "без открытого сокета проба не считается"


@pytest.mark.parametrize("change", ["port", "line"])
def test_changed_plan_reopens_the_socket_in_the_same_turn(caplog, change):
    """Цена ошибки: порт ответчика сменился, а сокет до перезапуска слушает прежний."""
    rig = make()
    rig.turn()
    if change == "port":
        rig.pair(port=PORT + 1)
        want = dict(purpose="quo_responder", addr=responder_addr("a"), port=PORT + 1, iface=IFACE)
    else:
        rig.pair("b")
        want = dict(purpose="quo_responder", addr=responder_addr("b"), port=PORT, iface=IFACE)
    rig.shift(PLAN_S)
    rig.mark()
    rig.turn()
    assert rig.names(*REOPEN) == REOPEN
    assert rig.args("host.socket") == [want]
    assert codes(caplog) == ["resp_open", "resp_closed", "resp_open"]


@pytest.mark.parametrize("what", ["lead.st_part", "peers.ifaces"])
def test_failed_plan_keeps_the_socket_and_is_told_once_per_episode(caplog, what):
    """Цена ошибки: занятая база на секунду закрывает ответчик, и лидер теряет голоса на ровном месте."""
    rig = make()
    rig.turn()
    rig.breaks(what)
    for s in range(3):
        rig.shift(PLAN_S)
        rig.probe("a1", s + 1)
        rig.turn()
    assert rig.count("dgram.close") == 0 and rig.count("host.socket") == 1
    assert len(rig.sent()) == 3, "проба обслужена тем же оборотом"
    assert len(lines(caplog, "resp_plan")) == 1
    rig.mends(what)
    rig.shift(PLAN_S)
    rig.turn()
    rig.breaks(what)
    rig.shift(PLAN_S)
    rig.turn()
    assert len(lines(caplog, "resp_plan")) == 2
    assert rig.count("dgram.close") == 0


def test_failed_plan_is_retried_only_after_the_plan_step():
    """Цена ошибки: сбойное чтение плана повторяется каждым оборотом."""
    rig = make()
    rig.breaks("lead.st_part")
    rig.turn()
    assert rig.count("host.socket") == 0 and rig.waits() == [1.0], "плана нет — сокета нет, оборот ждёт"
    rig.shift(PLAN_S - 0.5)
    rig.turn()
    assert rig.count("lead.st_part") == 1
    rig.mends("lead.st_part")
    rig.shift(0.5)
    rig.turn()
    assert rig.count("lead.st_part") == 2 and rig.count("host.socket") == 1


def test_recreated_interface_reopens_the_socket_in_the_same_turn(caplog):
    """Цена ошибки: после перезапуска AWG сокет привязан к исчезнувшему интерфейсу и проб не слышит."""
    rig = make()
    rig.turn()
    rig.index[IFACE] = 9
    rig.shift(PLAN_S)
    rig.mark()
    rig.turn()
    assert rig.names(*REOPEN) == REOPEN
    assert codes(caplog) == ["resp_open", "resp_reopen", "resp_open"]
    rig.shift(PLAN_S)
    rig.mark()
    rig.turn()
    assert rig.names(*REOPEN) == [], "новый индекс запомнен"


def test_reopen_ignores_the_retry_term_of_an_earlier_refusal(caplog):
    """Цена ошибки: пересозданный интерфейс ждёт срока повтора, которого никто не назначал."""
    rig = make()
    rig.turn()
    rig.index[IFACE] = 9
    rig.breaks("host.socket", host_refused())
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("host.socket") == 2 and codes(caplog) == ["resp_open", "resp_reopen", "resp_sock"]


@pytest.mark.parametrize("how", ["absent", "raises"])
def test_unknown_interface_index_keeps_the_socket(caplog, how):
    """Цена ошибки: интерфейс на миг пропал — ответчик закрыт, хотя вернётся тот же."""
    rig = make()
    rig.turn()
    if how == "absent":
        rig.index[IFACE] = 0
    else:
        rig.breaks("ifindex")
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("dgram.close") == 0 and rig.count("host.socket") == 1
    assert codes(caplog) == ["resp_open"]


def test_index_unknown_at_open_costs_one_extra_open():
    """Цена ошибки: индекс, не узнанный при открытии, навсегда прячет пересоздание интерфейса."""
    rig = make()
    rig.index[IFACE] = 0
    rig.turn()
    rig.index[IFACE] = 9
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("host.socket") == 2
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("host.socket") == 2 and rig.count("dgram.close") == 1


def test_refused_socket_is_retried_after_the_retry_term(caplog):
    """Цена ошибки: отказ службы хоста (адреса ответчика ещё нет) повторяется каждым оборотом либо никогда."""
    rig = make()
    rig.breaks("host.socket", host_refused())
    rig.turn()
    assert codes(caplog) == ["resp_sock"] and rig.waits() == [1.0], "оборот вернулся и ждал на шве"
    rig.shift(RESP_SOCK_RETRY_S - 1)
    rig.turn()
    assert rig.count("host.socket") == 1
    rig.shift(1)
    rig.turn()
    assert rig.count("host.socket") == 2


def test_refusal_is_told_once_per_episode(caplog):
    """Цена ошибки: журнал забит одной и той же строкой каждые пять секунд."""
    rig = make()
    rig.breaks("host.socket", host_refused())
    for _ in range(3):
        rig.turn()
        rig.shift(RESP_SOCK_RETRY_S)
    assert rig.count("host.socket") == 3 and codes(caplog) == ["resp_sock"]
    rig.mends("host.socket")
    rig.turn()
    assert codes(caplog) == ["resp_sock", "resp_open"]
    rig.responder.close()
    rig.breaks("host.socket", host_refused())
    rig.turn()
    assert codes(caplog) == ["resp_sock", "resp_open", "resp_sock"]


def test_failed_adopt_is_a_refusal_with_a_retry(caplog):
    """Цена ошибки: дескриптор не стал сокетом, а ответчик считает себя открытым и молчит."""
    rig = make()
    rig.breaks("dgram.adopt", OSError("DUMMY"))
    rig.turn()
    assert codes(caplog) == ["resp_sock"] and rig.waits() == [1.0]
    rig.probe("a1")
    rig.turn()
    assert rig.count("host.socket") == 1 and rig.count("lead.probe_in") == 0
    rig.mends("dgram.adopt")
    rig.shift(RESP_SOCK_RETRY_S)
    rig.turn()
    assert rig.count("host.socket") == 2 and codes(caplog) == ["resp_sock", "resp_open"]


@pytest.mark.parametrize("changed", [False, True])
def test_changed_plan_is_tried_without_the_retry_term(caplog, changed):
    """Цена ошибки: новый порт ждёт срока повтора, назначенного отказом прежнего."""
    rig = make()
    rig.breaks("host.socket", host_refused())
    rig.on_socket = lambda: rig.shift(2)             # служба хоста отвечала две секунды: отказ позже плана
    rig.turn()
    rig.on_socket = None
    rig.shift(PLAN_S - 2)                            # план уже перечитывается, срок повтора ещё идёт
    if changed:
        rig.pair(port=PORT + 1)
    rig.turn()
    assert rig.count("host.socket") == (2 if changed else 1)
    assert len(lines(caplog, "resp_sock")) == (2 if changed else 1), "отказ нового желаемого — новый эпизод"

"""Сборка сокетов кворума: оборот долгой задачи ведёт своих голосующих без такта."""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.reserve.quorum.own_voter import OwnVoters
from awgbot.agent.reserve.quorum.sock_build import Socks
from awgbot.agent.reserve.quorum.sock_model import REPLY_POLL_S
from awgbot.agent.reserve.quorum.sockets import Sockets
from tests5.reserve.qsock._own import H, STEP, Stop, lead_fits, make, view_fits, want_h, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def spin_until(rig, probes: int) -> None:
    """Обороты долгой задачи, пока у зонда не наберётся столько проб."""
    stop = Stop()
    for _ in range(80):
        if len(rig.net(H).tried) >= probes:
            return
        rig.socks.task.turn(stop)
    raise AssertionError("проба не ушла за отведённые обороты")


def test_build_gives_task_and_voters():
    rig = make(want_h(), build=True)
    assert isinstance(rig.socks, Socks) and isinstance(rig.socks.task, Sockets)
    assert isinstance(rig.socks.voters, OwnVoters)
    with pytest.raises(dataclasses.FrozenInstanceError):
        rig.socks.task = None
    assert len(rig.nets) == 1, "сборка завела сокеты зондов до такта"


def test_turns_alone_send_planned_probe_exactly_in_term():
    """Цена ошибки: сроки голосующих ждут такта — «да» лидеру второй стороны опаздывает на шаг такта."""
    rig = make(want_h(), build=True)
    rig.tick()
    rig.mark()
    rig.reply(H)
    spin_until(rig, 2)
    rig.reply(H)
    spin_until(rig, 3)
    assert rig.voters.view(H) == "see"
    at = rig.net(H).tried[2][2]
    rig.reply(H)
    spin_until(rig, 4)
    assert rig.net(H).tried[3][2] == pytest.approx(at + STEP, abs=1e-5)
    assert rig.probes(H)[3].w == "see"
    assert [a["purpose"] for a in rig.args("host.socket")] == ["quo_responder"], "сокет зонда открыт не тактом"


def test_responder_waits_short_while_reply_is_expected():
    rig = make(want_h(), build=True)
    rig.tick()
    resp = rig.nets[0]
    rig.socks.task.turn(Stop())
    assert 0 < resp.recvs[-1] <= REPLY_POLL_S
    rig.reply(H)
    rig.socks.task.turn(Stop())
    rig.socks.task.turn(Stop())
    assert resp.recvs[-1] > REPLY_POLL_S, "ответ пришёл, а оборот всё ещё частит"


def test_task_end_closes_probe_sockets_and_keeps_voters():
    rig = make(want_h(), build=True)
    rig.tick()
    rig.socks.task.run(Stop(turns=1))
    assert rig.net(H).fd is None and rig.net(H).closes == 1
    assert rig.voters.view(H) == "new"
    rig.tick()
    assert rig.net(H).fd is not None


def test_seams_fit_by_type():
    """Сами подписи сверяет проверка типов стенда; здесь — что шов взгляда отвечает как чтение."""
    rig = make(want_h(), build=True)
    assert callable(lead_fits)
    view = view_fits(rig.socks.voters)
    assert view(H) is None
    rig.tick()
    assert view(H) == "new"

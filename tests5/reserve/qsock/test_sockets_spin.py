"""Оборот сокетов кворума: ни одно сочетание отказов не крутит поток без ожидания.

Цена ошибки: отказ, который длится часами (нет адреса ответчика, занята база, сбоит машина лидера), превращает
долгую задачу в круг без пауз — процессор занят, журнал и база под нагрузкой.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.agent.reserve.quorum.sock_model import PLAN_S, POLL_S, RESP_SOCK_RETRY_S

from ._make import IFACE, host_refused, make, reply_to

FAULTS = ("sock", "plan", "iface", "recv", "voter", "due")
TURNS = 6


def _spoil(rig, faults) -> None:
    if "sock" in faults:
        rig.breaks("host.socket", host_refused())
    if "plan" in faults:
        rig.breaks("lead.st_part")
    if "iface" in faults:
        rig.iface = None
    if "recv" in faults:
        rig.breaks("dgram.recv")
    if "voter" in faults:
        rig.breaks("voters.turn")
    if "due" in faults:
        rig.breaks("lead.due")


def _waited(rig, faults) -> bool:
    """Оборот ждал целый шаг: на шве либо, когда приём сорвался, на событии остановки."""
    if "recv" in faults:
        return rig.stop.waits == [POLL_S]
    return rig.waits() == [POLL_S]


@pytest.mark.parametrize("faults", [c for n in range(1, len(FAULTS) + 1) for c in itertools.combinations(FAULTS, n)],
                         ids="+".join)
def test_no_combination_of_failures_spins_without_waiting(faults):
    """Цена ошибки: срок машины, который не удаётся исполнить, вместе с отказом сокета крутит поток без пауз."""
    rig = make()
    if {"recv", "voter", "due"} & set(faults):
        rig.lead_wait = 0                            # срок машины пришёл и не уходит: шаг оборота сбоит
        rig.voters_wait = 0
    _spoil(rig, faults)
    idle = []
    for n in range(TURNS):
        rig.mark()
        rig.stop.waits.clear()
        rig.spin()
        assert rig.count("lead.due") == 1 and rig.count("voters.turn") == 1, "сбой шага остальных не отменяет"
        if not _waited(rig, faults):
            idle.append(n)
    assert idle in ([], [0]), "без ожидания — не больше первого оборота, пока сбой ещё не случился"


@pytest.mark.parametrize("faults", [c for n in range(1, len(FAULTS) + 1) for c in itertools.combinations(FAULTS, n)],
                         ids="+".join)
def test_probe_is_answered_once_any_combination_of_failures_is_over(faults):
    """Цена ошибки: после полосы отказов ответчик остаётся немым до перезапуска."""
    rig = make()
    _spoil(rig, faults)
    for _ in range(3):
        rig.spin()
    rig.fail.clear()
    rig.iface = IFACE
    rig.shift(max(PLAN_S, RESP_SOCK_RETRY_S))        # срок плана и срок повтора сокета вышли
    rig.spin()
    p = rig.probe("a1", 9)
    rig.mark()
    rig.spin()
    assert rig.args("lead.probe_in") == [{"p": p}]
    assert [data for data, _ in rig.sent()] == [reply_to(p).encode()]

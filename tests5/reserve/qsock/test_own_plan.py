"""Такт своих голосующих: сбой освежения одной записи не оставляет остальные без сокета и проб."""
from __future__ import annotations

import pytest

from tests5.reserve.qsock._own import H, PROBE_H, R, lines, make, want_h, want_r, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def test_refresh_failure_of_one_interface_leaves_the_other(caplog):
    """Цена ошибки: нежданный сбой на записи к своему клону — и зонд к ответчику второй стороны этим тактом без
    сокета."""
    rig = make(want_h(), want_r())
    left = [RuntimeError("DUMMY")]

    def once():
        if left:
            raise left.pop()

    rig.on_net = once                                    # первой по алфавиту освежается запись к своему клону
    rig.voters.probe_tick(dict(rig.want))                # мимо такта стенда: он ждёт сокет на каждое новое имя
    assert rig.voters.names() == (H,) and len(rig.nets) == 1
    net = rig.nets[0]
    net.name = H
    rig.by_name[H] = net
    assert [a["addr"] for a in rig.args("host.socket")] == [PROBE_H] and net.fd is not None
    assert rig.probes(H)[0].w == "new" and rig.flags() == [True]
    assert [a[:2] for a in lines(caplog, "voter_tick")] == [("voter_tick", "plan")]
    rig.tick()
    assert rig.voters.names() == (R, H) and rig.net(R).fd is not None
    assert rig.probes(R)[0].w == "new"
    assert len(lines(caplog, "voter_tick")) == 1


def test_refresh_failure_keeps_blindness_told_when_far_voter_is_missing():
    """Сбой пришёлся на запись к ответчику второй стороны: голосующего к нему нет — стороне лидера сказано."""
    rig = make(want_h())
    left = [RuntimeError("DUMMY")]

    def once():
        if left:
            raise left.pop()

    rig.on_net = once
    rig.voters.probe_tick(dict(rig.want))
    assert rig.voters.names() == () and rig.flags() == [False]

"""Такт своих голосующих: кто заведён, кто снят, что несёт первая проба."""
from __future__ import annotations

import pytest

from tests5.reserve.qsock._own import (H, H_PORT, PORT, PROBE_H, R, RESP_A_CLONE, RESP_B, STEP, lines, make, peer_st,
                                       quo, up, want_h, want_r, watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def test_first_tick_brings_voter_socket_and_probe(caplog):
    """Цена ошибки: голосующий заведён, а первая проба ждёт следующего такта — лидер второй стороны без «да»."""
    rig = up(want_h())
    assert rig.voters.view(H) == "new"
    assert [a[1] for a in lines(caplog, "voter_new")] == [H]
    assert rig.args("host.socket") == [dict(purpose="quo_probe", addr=PROBE_H, port=None, iface=None)]
    assert len(rig.args("net.adopt")) == 1 and rig.net(H).fd is not None
    (data, to, _), = rig.net(H).tried
    assert to == (RESP_B, H_PORT)
    p = rig.probes(H)[0]
    assert (p.l, p.g, p.n, p.e, p.w, p.h) == ("b", 4, "a", 0, "new", False)
    assert b'"h"' not in data


def test_port_not_named_is_own_port():
    rig = up(want_h(port=None))
    assert rig.net(H).tried[0][1] == (RESP_B, PORT)


@pytest.mark.parametrize("case", ["no_st", "no_quo", "other_line"])
def test_generation_not_named_goes_as_one(case):
    """Её `st` ещё нет или он о другой линии: поколение не названо — в пробе единица, не ноль."""
    rig = make(want_h())
    rig.peer = {"no_st": None, "no_quo": peer_st(None), "other_line": peer_st(quo("a", g=4))}[case]
    rig.tick()
    assert rig.probes(H)[0].g == 1


def test_clone_voter_takes_generation_of_own_proposed_members():
    rig = up(want_r())
    p = rig.probes(R)[0]
    assert (p.l, p.g, p.n, p.w) == ("a", 6, "a", "new")
    assert rig.net(R).tried[0][1] == (RESP_A_CLONE, PORT)


def test_clone_voter_without_members_sends_one():
    rig = make(want_r())
    rig.members = None
    rig.tick()
    assert rig.probes(R)[0].g == 1


def test_name_left_wanted_drops_voter_and_socket(caplog):
    rig = up(want_h(), want_r())
    rig.wants(want_r())
    rig.tick()
    assert rig.net(H).closes >= 1 and rig.net(H).fd is None
    assert rig.voters.view(H) is None and rig.voters.names() == (R,)
    assert [a[1] for a in lines(caplog, "voter_gone")] == [H]
    assert rig.net(R).fd is not None


def test_second_tick_keeps_machine_and_socket():
    """Цена ошибки: каждый такт заводит машину заново — взгляд не набирается никогда."""
    rig = up(want_h())
    rig.seeing(H)
    rig.mark()
    rig.tick()
    assert rig.count("host.socket") == 0 and len(rig.nets) == 1
    assert rig.voters.view(H) == "see"


def test_changed_probe_addr_reopens_socket_same_tick():
    rig = up(want_h())
    rig.seeing(H)
    rig.wants(want_h(addr="192.0.2.77"))
    rig.mark()
    rig.tick()
    assert rig.names("net.close", "host.socket", "net.adopt") == ["net.close", "host.socket", "net.adopt"]
    assert rig.args("host.socket")[0]["addr"] == "192.0.2.77"
    assert rig.voters.view(H) == "see" and len(rig.nets) == 1 and rig.net(H).fd is not None


def test_no_pair_drops_everything_and_says_nothing_about_blindness(caplog):
    rig = up(want_h(), want_r())
    rig.st = None
    rig.mark()
    rig.tick()
    assert rig.voters.names() == ()
    assert all(n.fd is None and n.closes >= 1 for n in rig.nets)
    assert rig.count("lead.probe_sent") == 0
    assert sorted(a[1] for a in lines(caplog, "voter_gone")) == [R, H]


def test_unknown_own_side_keeps_voters_and_deadlines_run(caplog):
    """«Не узнать» — не «пары нет»: голосующие и сокеты целы, сроки идут запасным путём."""
    rig = up(want_h())
    rig.settle(H)
    rig.breaks("lead.st_part")
    rig.wants()
    rig.mark()
    for _ in range(3):
        rig.shift(STEP)
        rig.reply(H)
        rig.tick()
    assert rig.voters.names() == (H,) and rig.voters.view(H) == "see"
    assert rig.net(H).closes == 0 and rig.count("host.socket") == 0
    assert rig.count("net.send") == 3
    assert len(lines(caplog, "voter_plan")) == 1
    assert [f for f in rig.flags() if f is False] == []
    rig.mends("lead.st_part")
    rig.wants(want_h())
    rig.tick()
    rig.breaks("lead.st_part")
    rig.tick()
    assert len(lines(caplog, "voter_plan")) == 2


def test_changed_own_line_replaces_voters(caplog):
    rig = up(want_h())
    rig.seeing(H)
    old = rig.net(H)
    rig.pair("b")
    rig.tick()
    assert [a[1] for a in lines(caplog, "voter_gone")] == [H]
    assert old.fd is None and rig.net(H) is not old
    assert rig.voters.view(H) == "new"
    assert rig.probes(H)[0].n == "b"


@pytest.mark.parametrize("source, name, g", [("session.peer_st", H, 4), ("lead.proposed", R, 6)])
def test_unknown_generation_keeps_previous(source, name, g, caplog):
    rig = up(want_h() if name == H else want_r())
    rig.settle(name)
    rig.breaks(source)
    for _ in range(3):
        rig.shift(STEP)
        rig.reply(name)
        rig.tick()
    assert len(lines(caplog, "voter_gen")) == 1
    assert [p.g for p in rig.probes(name)] == [g] * 6
    rig.mends(source)
    rig.tick()
    rig.breaks(source)
    rig.tick()
    assert len(lines(caplog, "voter_gen")) == 2


def test_unexpected_failure_of_deadlines_stays_inside_the_tick(caplog):
    """Нежданное из оборота долгая задача ловит сама; такт его наружу не выпускает и называет раз на эпизод."""
    rig = make(want_h())
    rig.breaks("spread")
    for _ in range(3):
        rig.tick()
    assert len(lines(caplog, "voter_tick")) == 1 and rig.net(H).tried == []
    with pytest.raises(RuntimeError):
        rig.turn()
    rig.mends("spread")
    rig.tick()
    assert [p.w for p in rig.probes(H)] == ["new"] and rig.flags() == [True]
    rig.breaks("spread")
    rig.shift(STEP)
    rig.tick()
    assert len(lines(caplog, "voter_tick")) == 2


def test_new_voter_with_unknown_generation_sends_one(caplog):
    rig = make(want_h())
    rig.breaks("session.peer_st")
    rig.tick()
    assert rig.probes(H)[0].g == 1 and len(lines(caplog, "voter_gen")) == 1

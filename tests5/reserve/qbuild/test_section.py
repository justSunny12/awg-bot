"""Раздел `quorum` документа шлюза: когда раздела нет, из чего он собран, отпечаток, сбои источников."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.quorum.model import threshold
from awgbot.agent.reserve.quorum.probe_side import probe_text
from awgbot.agent.wire.gwchan import check_conf, prints
from awgbot.agent.wire.gwchan.doc import QuorumPoint
from awgbot.agent.wire.quorum.members import MembersForm
from tests5.reserve.qbuild._units import MEMBERS, codes, lines, make, point, watched

EP = "198.51.100.21"                     # адрес, по которому шлюз слота 1 достучался до сервера
SOURCES = ("st_part", "proposed", "channel", "point", "epoch")


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def rig_of(source: str = ""):
    rig = make()
    rig.srv_ep[1] = EP
    if source == "proposed":              # предложенный состав читается, только пока действующего нет
        rig.put(g=0, members=())
        rig.proposed = MembersForm("a", 4, MEMBERS)
    return rig


# ── раздела нет ──────────────────────────────────────────────────────────────
def test_no_pair_no_section(caplog):
    rig = rig_of()
    rig.st = None
    assert rig.sections.of(1) is None
    assert codes(caplog) == []


def test_no_members_at_all_no_section():
    rig = rig_of()
    rig.put(g=0, members=())
    assert rig.sections.of(1) is None


def test_proposed_members_of_the_other_line_give_no_section():
    rig = rig_of()
    rig.put(g=0, members=())
    rig.proposed = MembersForm("b", 4, ("a", "b", "b1"))
    assert rig.sections.of(1) is None


def test_a_gateway_outside_the_members_gets_no_section(caplog):
    rig = rig_of()
    assert rig.sections.of(3) is None
    assert rig.probes.calls_of("probe_for") == [], "зонд спрошен для шлюза не из состава"
    assert codes(caplog) == []


def test_two_servers_alone_give_no_section():
    rig = rig_of()
    rig.put(members=("a", "b"))
    assert rig.sections.of(1) is None


def test_a_slot_outside_the_node_plan_gets_no_section(caplog):
    rig = rig_of()
    assert rig.sections.of(0) is None
    assert rig.slots.calls_of("channel") == []
    assert codes(caplog) == []


def test_no_probe_to_the_server_no_section(caplog):
    rig = rig_of()
    rig.no_probe.add("h")
    assert rig.sections.of(1) is None
    assert codes(caplog) == []


def test_a_body_without_a_print_is_not_given(caplog, monkeypatch):
    """Цена ошибки: шлюз получает раздел, который не может сверить, и перезапрашивает документ по кругу."""
    rig = rig_of()
    monkeypatch.setattr(prints, "quorum_print", lambda sec: "")
    assert rig.sections.of(1) is None
    assert [a[1:] for a in lines(caplog, "section_print")] == [(1,)]
    assert lines(caplog, "section_failed") == []


@pytest.mark.parametrize("source", SOURCES)
def test_a_failing_source_gives_no_section_and_one_line_per_episode(caplog, source):
    """Цена ошибки: сбой чтения роняет сборку документа шлюза либо засыпает журнал строкой на каждый документ."""
    rig = rig_of(source)
    rig.breaks(source)
    assert [rig.sections.of(1) for _ in range(3)] == [None, None, None]
    assert [a[1:] for a in lines(caplog, "section_failed")] == [(1, "RuntimeError")]
    rig.mends(source)
    assert rig.sections.of(1) is not None
    rig.breaks(source)
    assert rig.sections.of(1) is None
    assert len(lines(caplog, "section_failed")) == 2


def test_a_quiet_no_closes_the_episode_too(caplog):
    rig = rig_of()
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    rig.mends("channel")
    rig.no_probe.add("h")
    assert rig.sections.of(1) is None    # без исключения: эпизод сбоя закрыт
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    assert len(lines(caplog, "section_failed")) == 2


def test_a_failure_of_one_slot_does_not_silence_another(caplog):
    rig = rig_of()
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    assert rig.sections.of(2) is None
    assert rig.sections.of(1) is None
    assert [a[1] for a in lines(caplog, "section_failed")] == [1, 2]


# ── состав и поля ────────────────────────────────────────────────────────────
def test_the_acting_members_go_into_the_section():
    rig = rig_of()
    rig.proposed = MembersForm("a", 4, ("a", "b", "a1"))      # предложенный рядом с действующим не берётся
    body = rig.sections.of(1).body
    assert (body.l, body.g, body.members, body.port, body.e) == ("a", 3, MEMBERS, 8790, 7)
    assert body.t == threshold(len(MEMBERS) - 1) == 2
    assert rig.lead.calls_of("proposed") == []


def test_three_nodes_need_both_voters():
    rig = rig_of()
    rig.put(members=("a", "b", "a1"))
    assert rig.sections.of(1).body.t == threshold(2) == 2
    assert rig.sections.of(2) is None


def test_proposed_members_stand_in_until_there_are_acting_ones():
    """Цена ошибки: шлюз нового состава не получает зонд и не может проголосовать, пока состав не вступил в силу."""
    rig = rig_of()
    rig.put(g=0, members=())
    rig.proposed = MembersForm("a", 4, ("a", "b", "a1"))
    body = rig.sections.of(1).body
    assert (body.l, body.g, body.members, body.t) == ("a", 4, ("a", "b", "a1"), 2)


def test_a_switched_off_quorum_keeps_the_section():
    rig = rig_of()
    rig.put(active=False, why=("timing",))
    assert rig.sections.of(1) is not None


def test_the_timing_is_the_digits_of_the_leader():
    rig = rig_of()
    rig.put(tm=replace(rig.st.tm, probe_seconds=16, pause_seconds=120))
    assert dict(rig.sections.of(1).body.timing) == rig.st.tm.to_dict()


def test_the_probe_to_the_server_goes_to_the_proven_address():
    rig = rig_of()
    body = rig.sections.of(1).body
    asked = rig.probes.calls_of("probe_for")
    assert asked[0] == {"node": "a1", "target": "h", "host": EP}
    assert asked[1]["node"] == "a1" and asked[1]["target"] == "r" and asked[1]["host"] is None
    assert body.probes["h"] == probe_text(rig.issued[("a1", "h")])
    assert f"Endpoint = {EP}:51820" in body.probes["h"]


def test_without_a_proven_address_the_probe_side_picks_the_host():
    rig = rig_of()
    rig.sections.of(2)
    assert rig.probes.calls_of("probe_for")[0] == {"node": "a2", "target": "h", "host": None}


def test_the_probe_to_the_clone_is_optional():
    rig = rig_of()
    both = rig.sections.of(1).body.probes
    assert set(both) == {"h", "r"}
    assert both["r"] == probe_text(rig.issued[("a1", "r")])
    rig.no_probe.add("r")
    assert set(rig.sections.of(1).body.probes) == {"h"}


def test_the_point_of_the_gateway_or_zeros():
    rig = rig_of()
    assert rig.sections.of(1).body.point == QuorumPoint(x=0, y="", q_gen=0, qf="")
    rig.points[1] = point(1)
    assert rig.sections.of(1).body.point == point(1)
    assert rig.sections.of(2).body.point == QuorumPoint(x=0, y="", q_gen=0, qf="")
    assert rig.point_of.calls[-1] == (2,)


def test_the_print_is_the_print_of_the_body():
    rig = rig_of()
    sec = rig.sections.of(1)
    assert sec.print and sec.print == prints.quorum_print(sec.body)


def test_the_print_follows_the_point_the_epoch_and_the_digits():
    """Цена ошибки: шлюз считает документ прежним и не берёт новую точку, эпоху или цифры."""
    rig = rig_of()
    seen = [rig.sections.of(1).print]
    rig.points[1] = point(1)
    seen.append(rig.sections.of(1).print)
    rig.points[1] = point(1, gen=2)
    seen.append(rig.sections.of(1).print)
    rig.epoch = 8
    seen.append(rig.sections.of(1).print)
    rig.put(tm=replace(rig.st.tm, probe_seconds=16))
    seen.append(rig.sections.of(1).print)
    assert len(set(seen)) == len(seen)
    assert rig.sections.of(1).print == seen[-1], "тот же раздел — другой отпечаток"


@pytest.mark.parametrize("with_point", [False, True])
def test_the_body_passes_the_check_of_the_gateway(with_point):
    rig = rig_of()
    if with_point:
        rig.points[1] = point(1)
    body = rig.sections.of(1).body
    checked = check_conf.check_quorum(body)
    assert (checked.l, checked.g, checked.members, checked.t, checked.port, checked.e) == \
        (body.l, body.g, body.members, body.t, body.port, body.e)
    assert set(checked.probes) == {"h", "r"}
    assert checked.point == body.point
    assert dict(checked.timing) == dict(body.timing)


def test_nothing_secret_reaches_the_journal(caplog, monkeypatch):
    rig = rig_of()
    rig.points[1] = point(1)
    assert rig.sections.of(1) is not None
    rig.breaks("epoch")
    assert rig.sections.of(1) is None
    rig.mends("epoch")
    monkeypatch.setattr(prints, "quorum_print", lambda sec: "")
    assert rig.sections.of(1) is None
    assert set(codes(caplog)) == {"section_failed", "section_print"}
    secrets = rig.secrets()
    assert len(secrets) == 7              # ключи двух зондов и `y` точки
    assert not [s for s in secrets if s in caplog.text]

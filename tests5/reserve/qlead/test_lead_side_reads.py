"""Сторона лидера кворума: чтения для стороны зондов — предложенный состав и отъезд."""
from __future__ import annotations

from ._make import make


def test_proposed_is_the_offered_members_and_none_without_a_pair(tmp_path):
    """Цена ошибки: ключи зондов и слово `qprobe` собраны не по тому составу, по которому идёт `qmem`."""
    rig = make(tmp_path, paired=False)
    assert rig.side.proposed() is None
    rig.pair()
    rig.side.tick()
    first = rig.side.proposed()
    assert first is not None and first == rig.data().mine and first.l == "a"
    rig.gateways(1, 2, 3)
    rig.side.tick()
    second = rig.side.proposed()
    assert second == rig.data().mine and "a3" in second.members and second.g > first.g
    rig.unpair()
    assert rig.side.proposed() is None, "состав прежней пары отдан после её удаления"


def test_away_is_what_the_gateways_were_told(tmp_path):
    """Цена ошибки: зонд к своему клону не поднят в отъезде либо стоит дома."""
    rig = make(tmp_path).lead()
    assert rig.side.away() is False
    for state in ("pointing", "handing", "confirming", "away"):
        rig.put("out", state=state)
        assert rig.side.away() is True, state
    rig.put("out", state="home")
    assert rig.side.away() is False

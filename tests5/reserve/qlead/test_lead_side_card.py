"""Сторона лидера кворума: чтения карточки — роль ответчика и возраст проб голосующих."""
from __future__ import annotations

from ._make import make


def test_role_and_probe_ages_follow_the_machine(tmp_path):
    """Цена ошибки: карточка показывает «лидер» при ограждённой машине либо возраст проб, которых не было."""
    rig = make(tmp_path)
    assert rig.side.role() is None and rig.side.ages() == {}, "машины нет"
    rig.lead()
    assert rig.side.role() == "lead"
    rig.shift(4)
    ages = rig.side.ages()
    assert set(ages) == set(rig.voters()) and all(a == 4 for a in ages.values())
    rig.lose()
    assert rig.side.role() == "fenced"


def test_role_is_follow_while_my_users_are_away(tmp_path):
    rig = make(tmp_path).lead()
    rig.put("out", state="away")
    rig.side.tick()
    assert rig.side.role() == "follow"

"""Машина лидера: возраст последней пробы голосующего — чтение карточки.

Цена ошибки: карточка называет «видит» узел, чья проба старше окна «да», либо «молчит» — узел, который только что
ответил.
"""
from __future__ import annotations

from awgbot.agent.quorum import api
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, T, T0

A = M.ens(("b", "a1", "a2"))


def test_age_counts_from_the_last_probe_of_each_voter():
    ld = api.leader("a", EPOCH, T)
    ld.set_members(A, None, T0)
    assert ld.ages(T0) == {}, "проб не было — узлов нет"
    M.probe(ld, "a1", "see", T0)
    M.probe(ld, "b", "uns", T0 + 3)
    assert ld.ages(T0 + 5) == {"a1": 5.0, "b": 2.0}
    M.probe(ld, "a1", "sus", T0 + 9)
    assert ld.ages(T0 + 10) == {"a1": 1.0, "b": 7.0}, "новая проба узла — возраст заново"
    assert "a2" not in ld.ages(T0 + 10)

"""Корпус «до и после» восстановления по всем полям: каждый сценарий описания, слитый шагами текущего кода,
даёт ту же проекцию профилей, устройств, слотов, ключей состояния, администратора, закрытых адресов, не
вставших и мёртвых устройств, что слияние 4.2.0 (эталон снят кодом тега), с точностью до принятых отличий
`corpus.ALLOWED`.

Цена ошибки: правило шага, разошедшееся с 4.2.0 молча, — после восстановления у человека не то имя или
предел мест, доступ через шлюзы не тот, устройство шлюза у чужого владельца, слот без своего устройства или
с чужим линком, срок и квота администратора из чужой копии, устройство, которое не встало, — без строки в
итоге; запись копии с ключами прежнего шлюза остаётся пиром.
"""
from __future__ import annotations

from fnmatch import fnmatchcase

import pytest

from tests5.fixtures.restore420 import corpus, scenarios
from tests5.service.backups import _corpus


def _diff(tmp_path, name: str, allowed=corpus.ALLOWED) -> list[str]:
    sc = scenarios.by_name(name)
    got = _corpus.project(_corpus.merge(tmp_path, sc), _corpus.invites(sc))
    want = corpus.projection(name)
    return corpus.diff(name, got, prefixes=_corpus.paths(sc, want, got), allowed=allowed)


@pytest.mark.parametrize("name", corpus.names())
def test_the_result_of_the_merge_is_that_of_4_2_0_up_to_the_accepted(tmp_path, name):
    wrong = _diff(tmp_path, name)
    assert not wrong, "\n".join(wrong)


def test_each_accepted_difference_is_seen(tmp_path):
    """Каждое принятое отличие корпус видит в своих сценариях (иначе перечень врёт о том, чем 5.0
    отличается)."""
    names = [n for n in corpus.names() if any(fnmatchcase(n, s) for r in corpus.ALLOWED for s in r.scenarios)]
    seen = {r.reason for name in names
            for line in _diff(tmp_path / name, name, allowed=())
            for r in corpus.ALLOWED if r.covers(name, line.split(": ")[1])}
    assert {r.reason for r in corpus.ALLOWED} <= seen, "принятое отличие корпус не видит"


def test_the_uncompared_parts_are_only_those_without_a_counterpart():
    """Сравнение идёт по всем частям эталона, кроме тех, которых у текущего кода нет."""
    assert set(corpus.PARTS) - set(_corpus.UNCOMPARED) == {"profiles", "devices", "slots", "state",
                                                            *_corpus.WHOLE}

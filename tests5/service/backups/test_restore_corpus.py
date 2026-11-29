"""Корпус «до и после» восстановления по полям людей: каждый сценарий описания, слитый шагами текущего кода,
даёт ту же проекцию профилей, устройств, администратора, закрытых адресов и не вставших устройств, что
слияние 4.2.0 (эталон снят кодом тега), с точностью до принятых отличий `corpus.ALLOWED`.

Цена ошибки: правило шага, разошедшееся с 4.2.0 молча, — после восстановления у человека не то имя или
предел мест, устройство шлюза у чужого владельца, срок и квота администратора из чужой копии, устройство,
которое не встало, — без строки в итоге.
"""
from __future__ import annotations

from fnmatch import fnmatchcase

import pytest

from tests5.fixtures.restore420 import corpus, scenarios
from tests5.service.backups import _corpus

PEOPLE_ALLOWED = tuple(a for a in corpus.ALLOWED if not all(p.startswith("state/") for p in a.paths))


def _diff(tmp_path, name: str, allowed=corpus.ALLOWED) -> list[str]:
    sc = scenarios.by_name(name)
    got = _corpus.project(_corpus.merge(tmp_path, sc), _corpus.invites(sc))
    want = corpus.projection(name)
    return corpus.diff(name, got, prefixes=_corpus.people_paths(want, got), allowed=allowed)


@pytest.mark.parametrize("name", corpus.names())
def test_the_people_after_the_merge_are_those_of_4_2_0_up_to_the_accepted(tmp_path, name):
    wrong = _diff(tmp_path, name)
    assert not wrong, "\n".join(wrong)


def test_each_accepted_difference_in_the_people_is_seen(tmp_path):
    """Каждое принятое отличие по полям людей корпус видит в своих сценариях (иначе перечень врёт о том,
    чем 5.0 отличается)."""
    names = [n for n in corpus.names() if any(fnmatchcase(n, s) for r in PEOPLE_ALLOWED for s in r.scenarios)]
    seen = {r.reason for name in names
            for line in _diff(tmp_path / name, name, allowed=())
            for r in PEOPLE_ALLOWED if r.covers(name, line.split(": ")[1])}
    assert {r.reason for r in PEOPLE_ALLOWED} <= seen, "принятое отличие по полям людей корпус не видит"

"""Сквозной случай «включение голосования»: настоящие движок и стороны, от первого такта до включённого кворума."""
from __future__ import annotations

import pytest

from awgbot.agent.wire.quorum.words import QKeys, QMem, QMemOk
from tests5.reserve.qbuild._make import ENABLED, QKEYS_KEY, make, watched


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def test_voting_is_enabled_and_confirmed_through_the_engine(tmp_path, caplog):
    """Цена ошибки: стороны собраны, но действие над ключом до исполнителя не доходит — голосование не включается."""
    b = make(tmp_path)
    q, acked = b.q, False
    for _ in range(10):
        if b.rig.told(ENABLED):
            break
        q.tick()
        b.rig.engine.tick()
        mem = b.words(QMem)
        if mem and not acked:
            q.word_in(QMemOk(mem[-1].l, mem[-1].g))
            acked = True
    told = b.rig.told(ENABLED)
    assert len(told) == 1, [off.code for off in q.off()]

    assert b.raw(QKEYS_KEY) is not None
    keys = q.keys()
    assert keys is not None and keys.t == 2
    assert [(h.node, h.ok) for h in keys.holders] == [("b", False), ("a1", False), ("a2", False)]
    assert sorted(set(b.touched())) == [1, 2]
    assert keys.q_gen in [w.q_gen for w in b.words(QKeys)], "второму серверу сказан номер многочлена"

    q.word_in(b.ok_word())
    for slot in (1, 2):
        q.snapshot_in(slot, b.snapshot(b.quo()))
    keys = q.keys()
    assert keys is not None and all(h.ok for h in keys.holders)

    b.round()
    part = q.st_part()
    assert q.off() == () and part is not None and part.active

    section = q.sections(1)
    assert section is not None and section.body.point.q_gen == keys.q_gen and section.body.point.y
    assert q.sections(3) is None
    mine = q.mine()
    assert mine is not None and (mine.voters, mine.threshold) == (3, 2)

    gateways = told[0].fields["gateways"]
    assert [g["id"] for g in gateways] == [1, 2], "ссылки на слоты — по каталогу событий"

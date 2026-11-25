"""Лидер кворума гостя: вооружение машины судится по тому же снимку, по которому она сверена."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from awgbot.agent.reserve.quorum import guest_side, lead_fence

from ._make import make


def test_the_arming_is_judged_by_the_journal_of_the_synced_snapshot(tmp_path, monkeypatch):
    """Цена ошибки: вооружение считается по прежней строке и новому журналу — машина вооружена не по сверенному."""
    rig = make(tmp_path).word()
    judged = []

    def unarmed(x, d):
        judged.append(x.jrn)
        return lead_fence.unarmed(x, d)

    monkeypatch.setattr(guest_side, "lead_fence", SimpleNamespace(unarmed=unarmed))
    before = rig.jrn
    rig.jrn_then = replace(before, epoch=2)       # журнал сменится сразу после чтения сверки
    rig.side.tick()
    assert rig.jrn_then is None and rig.jrn.epoch == 2
    assert judged[0] == before, "журнал — тот, что прочитан сверкой, а не перечитанный"
    rig.side.tick()
    assert judged[-1].epoch == 2, "следующая сверка судит уже по новому журналу"

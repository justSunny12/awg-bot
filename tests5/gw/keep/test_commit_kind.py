"""Ответ на вопрос о копии настроек — коммит «данные» владельца `gw.keep`: он будит снимок и сбор блока."""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.wire.gwchan import keep

from ._make import MONTH, OWN_SAVED, SRV_FW, items


def test_an_answer_to_the_copy_question_is_a_data_commit_of_gw_keep(rig):
    rig.scene.saved = OWN_SAVED
    rig.open()
    it = items(SRV_FW)
    rig.back(it, why="device", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    got: list[Commit] = []
    rig.st.kernel.on_commit(got.append)
    rig.answer("keep_dev", keep.print_(it), False)
    assert any(c.kind == DATA and "gw.keep" in c.owners for c in got), [(c.kind, sorted(c.owners)) for c in got]

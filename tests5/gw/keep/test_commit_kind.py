"""Применённый блок копии настроек — коммит «данные» владельца `gw.keep`: он будит снимок и сбор блока."""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.wire.gwchan import keep

from ._make import MONTH, OWN_SAVED, SRV_FW, items


def test_a_block_of_another_device_applied_is_a_data_commit_of_gw_keep(rig):
    rig.scene.saved = OWN_SAVED
    rig.open()
    got: list[Commit] = []
    rig.st.kernel.on_commit(got.append)
    rig.back(items(SRV_FW), why="device", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    assert any(c.kind == DATA and "gw.keep" in c.owners for c in got), [(c.kind, sorted(c.owners)) for c in got]

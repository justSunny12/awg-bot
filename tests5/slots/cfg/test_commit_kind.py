"""Смена порта канала шлюзов — коммит «данные» владельца `slots`: на него опирается побудка тактов, читающих
порты канала.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit

from .test_unbuilt import _move_port


def test_a_moved_channel_port_is_a_data_commit_of_slots(w):
    w.usable_slot(1)
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    _move_port(w, 9797)
    assert any(c.kind == DATA and "slots" in c.owners for c in got), [(c.kind, sorted(c.owners)) for c in got]

"""Применённый документ сервера — коммит «данные» владельца `gw.cfg`: он будит снимок серверу с новыми
отпечатками.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.wire.gwchan import doc

from ._make import document


def test_applying_a_document_is_a_data_commit_of_gw_cfg(rig):
    rig.scene.box = None
    got: list[Commit] = []
    rig.st.kernel.on_commit(got.append)
    ack = rig.send(document(server=doc.ServerSec(name="srv-one")))
    assert ack is not None
    assert any(c.kind == DATA and "gw.cfg" in c.owners for c in got), [(c.kind, sorted(c.owners)) for c in got]

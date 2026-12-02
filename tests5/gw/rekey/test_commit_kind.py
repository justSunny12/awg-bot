"""Фиксация новых ключей линка — коммит «данные» владельца `gw.rekey`."""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit

from ._make import SERVER, switched


def test_fixing_the_new_keys_is_a_data_commit_of_gw_rekey(w):
    switched(w.st, w.p)
    got: list[Commit] = []
    w.st.base.kernel.on_commit(got.append)
    w.p.part.opened(SERVER)
    assert any(c.kind == DATA and "gw.rekey" in c.owners for c in got), [(c.kind, sorted(c.owners)) for c in got]

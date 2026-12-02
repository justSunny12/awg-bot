"""Запись заявки сопряжения — коммит «данные» владельца `slots`.

Цена ошибки: файервол читает заявки сопряжения, а коммит «счётчики» такты, ждущие записей `slots`, не будит —
порт заявки открывается только следующим периодом монитора.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import DATA, Commit


def test_writing_a_join_claim_is_a_data_commit_of_slots(w):
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    w.issue()
    mine = [c.kind for c in got if "slots" in c.owners]
    assert mine and set(mine) == {DATA}, f"запись заявки сопряжения зафиксирована не как данные: {mine}"

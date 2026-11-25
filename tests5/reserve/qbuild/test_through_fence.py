"""Сквозной случай «лишение кворума ровно в срок»: после проб — только обороты долгой задачи, без тактов."""
from __future__ import annotations

import pytest

from tests5.reserve.qbuild._make import make, watched
from tests5.reserve.qlead._make import T

TERM = T.yes_window_s + T.down_s


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def test_the_leader_is_fenced_by_the_long_task_exactly_at_the_term(tmp_path, caplog):
    """Цена ошибки: без тактов срок лишения не наступает (или наступает раньше) — два сервера пишут под одной
    эпохой либо лидер теряет право записи при живом кворуме."""
    b = make(tmp_path).leading()
    start, roles = b.mono(), len(b.rig.roles)
    turns: list[tuple[float, str, int]] = []
    while b.mono() - start < TERM and len(turns) < 1000:
        b.turn()
        turns.append((b.mono() - start, b.rig.state(), len(b.rig.roles)))

    early = [turn for turn in turns if turn[0] <= TERM - 1]
    assert early and early[-1][0] == pytest.approx(TERM - 1), "за секунду до срока оборот был"
    assert all(state == "leading" and written == roles for _, state, written in early), "ограждён раньше срока"

    at, state, _ = turns[-1]
    assert at == pytest.approx(TERM), "оборот проспал срок"
    assert state == "fenced"
    assert [role for role, _ in b.rig.roles[roles:]] == ["fenced"]
    mine = b.q.mine()
    assert mine is not None and mine.role == "fenced" and mine.yes == 0
    assert mine.fenced_since == b.rig.clock.moment()

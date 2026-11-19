"""Переход эпохи «на диск»: смена роли ставит на фиксацию транзакции вызывающего барьер `durable()`.

Внутри идущей транзакции SQLite режим `synchronous` не меняет, поэтому барьер — пустая правка строки эпохи под
`FULL` сразу после фиксации внешней транзакции; откат — барьера нет; несколько смен в одной транзакции — один барьер.

Цена ошибки: без барьера пропажа питания оставляет на диске прежнюю роль при уже начатых действиях перехода — база,
уступившая эпоху, после перезапуска снова пишет решения, и у пары два писателя; барьер на каждую смену в одной
транзакции — лишний fsync на каждом переходе; барьер после отката — коммит без перехода будит чужие такты; режим
`FULL`, оставшийся после перехода, — fsync на каждом опросе трафика.
"""
from __future__ import annotations

from typing import Callable

import pytest

from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.journal.store.model import JrnMeta

from ._make import Jst, following, holding, sync_level


def _watch(j: Jst) -> list[str]:
    """Операторы соединения потока по порядку: барьер виден как `PRAGMA synchronous = FULL`."""
    seen: list[str] = []
    j.kernel.conn().set_trace_callback(seen.append)
    return seen


def _full(seen: list[str]) -> int:
    return sum(1 for s in seen if "SYNCHRONOUS=FULL" in s.replace(" ", "").upper())


def _fenced(j: Jst) -> None:
    holding(j)
    with j.tx() as cur:
        j.store.fence(cur, "quorum")


def _acked(j: Jst) -> None:
    holding(j)
    j.write("INSERT INTO toy_dec (name) VALUES ('a')")
    j.store.acked_put(j.store.last_i())


Change = Callable[[JournalStore, object, JrnMeta], object]

CHANGES: dict[str, tuple[Callable[[Jst], object], Change]] = {
    "pass_": (holding, lambda s, c, m: s.pass_(c, holder="peer", role="following", why="x")),
    "adopt": (holding, lambda s, c, m: s.adopt(c, m.epoch + 2, why="x")),
    "hand_over": (_acked, lambda s, c, m: s.hand_over(c, why="x")),
    "lift": (holding, lambda s, c, m: s.lift(c, m.epoch + 3, why="x")),
    "follow_epoch": (following, lambda s, c, m: s.follow_epoch(c, m.epoch + 2)),
    "repoint": (following, lambda s, c, m: s.repoint(c, m.fork + 4, why="x")),
    "fence": (holding, lambda s, c, m: s.fence(c, "members")),
    "unfence": (_fenced, lambda s, c, m: s.unfence(c, "quorum")),
}


@pytest.mark.parametrize("op", sorted(CHANGES))
def test_after_a_role_change_the_barrier_runs_once_after_the_commit(main, op):
    prepare, change = CHANGES[op]
    prepare(main)
    before = main.meta()
    seen = _watch(main)
    commits = main.kernel.commits
    with main.tx() as cur:
        change(main.store, cur, before)
        assert _full(seen) == 0, f"{op}: барьер до фиксации перехода"
    assert main.meta() != before, f"{op}: условие — переход состоялся"
    assert _full(seen) == 1, f"{op}: барьер «на диск» после фиксации исполнен не один раз"
    assert main.kernel.commits == commits + 2, f"{op}: кроме перехода — не один коммит барьера"
    assert sync_level(main.kernel) == 1, f"{op}: после фиксации соединение не под NORMAL"


def test_rearm_puts_the_barrier_after_the_commit_as_well(guest):
    holding(guest)
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="yield", fork=0)
    seen = _watch(guest)
    with guest.tx() as cur:
        guest.store.rearm(cur, why="button")
        assert _full(seen) == 0
    assert _full(seen) == 1 and sync_level(guest.kernel) == 1


def test_several_role_changes_in_one_transaction_put_one_barrier(main):
    holding(main)
    seen = _watch(main)
    commits = main.kernel.commits
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
        main.store.fence(cur, "start")
        main.store.pass_(cur, holder="peer", role="following", why="x")
    assert _full(seen) == 1, "несколько смен одной транзакции — не один барьер"
    assert main.kernel.commits == commits + 2


def test_a_rolled_back_role_change_puts_no_barrier(main):
    holding(main)
    seen = _watch(main)
    commits = main.kernel.commits
    with pytest.raises(RuntimeError):
        with main.tx() as cur:
            main.store.pass_(cur, holder="peer", role="following", why="x")
            raise RuntimeError("переход сорвался")
    assert _full(seen) == 0, "барьер после отката перехода"
    assert main.kernel.commits == commits, "откат перехода закоммитил барьер"
    assert sync_level(main.kernel) == 1


def test_a_role_change_that_is_already_so_puts_no_barrier(main):
    holding(main)
    seen = _watch(main)
    with main.tx() as cur:
        assert main.store.pass_(cur, holder="self", role="holder", why="home") is None
    assert _full(seen) == 0, "«уже так» поставило барьер"


def test_the_next_transaction_with_a_role_change_gets_its_own_barrier(main):
    holding(main)
    seen = _watch(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    with main.tx() as cur:
        main.store.unfence(cur, "quorum")
    assert _full(seen) == 2, "барьер второй транзакции пропущен как уже исполненный"

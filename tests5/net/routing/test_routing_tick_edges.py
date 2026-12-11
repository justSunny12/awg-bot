"""Края такта живости и соседних путей: замечания при запуске о слоте в замене, вид фиксации снятия слота, отказ
замка записи такту, сброс окна посреди смены состава памяти.

Цена ошибки: замечание при запуске судит новую установку зондом в карантинный линк; фиксация снятия слота
считается «счётчиками» и не будит такты, ждущие коммита слотов; занятая другим писателем база оставляет такт с
захваченным замком переключения или с окном, сдвинутым без решения; ручное переключение падает, когда такт
заводит запись новому слоту.
"""
from __future__ import annotations

import sqlite3
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.agent.kernel.db import BUSY_TIMEOUT_MS
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.routing._core import Memory, SlotMem
from awgbot.agent.routing.live import window
from awgbot.agent.routing.store import ACTIVE
from tests5.kit import ManualSched

from ._make import FWMARK, World, slot, two
from ._run import LIVE, tick


def _probes(w: World, mark: int) -> int:
    return sum(1 for op, a in w.route.journal if op == "route.probe" and a["mark"] == mark)


# ── замечания при запуске ────────────────────────────────────────────────────

@pytest.mark.parametrize("n,mark,want", [(1, FWMARK, [("active_down", 1)]), (2, 1 << 2, [("standby_down", 2)])])
def test_a_slot_in_replacement_is_not_probed_for_the_start_remarks(make, n, mark, want):
    """Слот в замене — недоступен без зонда: карантин наружу не пускает, и прежний выпуск, мерявший все слоты,
    давал строку и несущему, и резервному."""
    w = two(make)
    w.slot_list = [slot(s.id, preferred=s.preferred, replacing=s.id == n) for s in w.slot_list]
    w.route.journal.clear()
    got = [(r.code, r.data.get("slot")) for r in w.built.remarks() if r.code in ("active_down", "standby_down")]
    assert _probes(w, mark) == 0, "линк в карантине зондируется"
    assert got == want


# ── вид фиксации снятия слота ────────────────────────────────────────────────

def test_forget_after_a_data_write_leaves_a_data_commit_that_wakes_a_slots_job(make):
    w = two(make)
    s = ManualSched("routing", order=SERVER_ORDER)
    s.add_all([Job(name="routing.probe_x", when=OnDemand(), run=lambda: None, wake=("slots",))])
    kinds: list[str] = []
    w.kernel.on_commit(lambda cm: kinds.append(cm.kind))
    w.kernel.on_commit(s.committed)
    conn = w.kernel.conn()
    conn.execute("CREATE TEMP TABLE t(x)")
    with w.kernel.tx(immediate=True, owner="slots"):
        conn.execute("INSERT INTO temp.t VALUES (1)")          # строка слота и его ключи — запись данных
        w.serves("Traffic").forget(2)
    assert kinds[-1] == "data", "снятие слота зафиксировано как счётчики"
    assert s.woken() == ("routing.probe_x",)


# ── отказ замка записи ───────────────────────────────────────────────────────

def _switch_free(lock: Any) -> bool:
    got: list[bool] = []

    def take() -> None:
        ok = lock.acquire(timeout=5)
        got.append(ok)
        if ok:
            lock.release()
    t = threading.Thread(target=take)
    t.start()
    t.join()
    return got == [True]


def test_a_tick_refused_the_write_lock_leaves_the_switch_free_and_the_memory_whole(make):
    w = two(make)
    c = w.rt._core
    w.route.alive.discard(1)
    windows = {n: list(m.window) for n, m in c.mem.slots.items()}
    verdicts, rows = dict(c.mem.verdicts), (c.store.slot(1), c.store.slot(2))
    other = sqlite3.connect(w.kernel.path)
    other.execute("BEGIN IMMEDIATE")
    w.kernel.conn().execute("PRAGMA busy_timeout = 50")
    try:
        with pytest.raises(WriteBusy):
            w.clock.shift(seconds=31)
            w.tick(LIVE)
    finally:
        other.rollback()
        other.close()
        w.kernel.conn().execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    assert _switch_free(c.switch), "замок переключения остался захваченным"
    assert {n: list(m.window) for n, m in c.mem.slots.items()} == windows, "окно сдвинуто без решения"
    assert dict(c.mem.verdicts) == verdicts and (c.store.slot(1), c.store.slot(2)) == rows
    tick(w, 6)
    assert c.store.get(ACTIVE) == "2", "следующие такты не решают"


# ── сброс окна ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("which", [None, 2])
def test_a_window_reset_survives_a_new_record_made_during_it(which):
    mem = Memory()
    c: Any = SimpleNamespace(mem=mem)
    window.claim(c, [slot(1), slot(2)])

    class Claiming(SlotMem):
        """Такт заводит запись новому слоту, пока ручное переключение сбрасывает окна."""
        def __setattr__(self, k: str, v: Any) -> None:
            super().__setattr__(k, v)
            if k == "window" and getattr(self, "armed", False):
                object.__setattr__(self, "armed", False)
                window.claim(c, [slot(1), slot(2), slot(3)])

    rec = Claiming(born=mem.slots[2].born)
    object.__setattr__(rec, "armed", True)
    mem.slots[2] = rec
    window.reset(c, which)
    assert sorted(mem.slots) == [1, 2, 3] and mem.slots[2].window == []

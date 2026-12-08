"""Покой документа: снимок без новостей — коммит «счётчики» (верхние такты не будятся), сверка доставки читает
шлюзовую сторону линка (секрет у службы хоста) раз на живой слот за ход.

Цена ошибки: каждая дельта снимка будит такты обновлений, копий, маршрутизации и файервола; секрет линка читается
дважды за ход на каждый слот на связи.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import COUNTERS, DATA

from ._make import Sess, first_doc, settled


def _slots(got):
    return [c.kind for c in got if "slots" in c.owners]


def test_a_snapshot_without_news_is_a_counters_commit_and_news_are_data(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    got: list = []
    w.kernel.on_commit(got.append)
    w.clock.shift(seconds=30)
    s.delta()
    s.settle()
    assert _slots(got) and set(_slots(got)) == {COUNTERS}, [(c.kind, sorted(c.owners)) for c in got]
    got.clear()
    s.delta(egress_ok=False)
    s.settle()
    assert DATA in _slots(got), [(c.kind, sorted(c.owners)) for c in got]


def test_the_delivery_tick_reads_the_link_side_once_per_live_slot(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    settled(s, first_doc(s))
    w.trail.clear()
    w.tick("slots.deliver")
    reads = [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]
    assert len(reads) == 1, f"сторона линка прочитана {len(reads)} раз за ход"

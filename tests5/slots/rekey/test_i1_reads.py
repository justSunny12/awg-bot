"""Шаг I1 такта сроков не читает секрет линка на каждом ходе: прочитанный I1 шлюзовой стороны верен, пока не сменилась
запись смены ключей, заявка, линк или устройство слота и не вышел час; смена записи или час — читается заново; память
снятого слота уходит.

Цена ошибки: секрет линка у службы хоста — дважды в минуту на каждый слот в покое; либо смена ключей прошла, а такт
сверяет I1 по прежнему прочитанному и везёт I1 повторно (или не везёт).
"""
from __future__ import annotations

from awgbot.agent.slots.rekey._i1 import RECHECK_S


def _live_reads(w):
    return [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]


def test_the_i1_step_reads_the_link_side_again_only_after_a_record_changes(w):
    w.slot(1)
    w.tick("slots.terms")
    w.trail.clear()
    w.tick("slots.terms")
    assert _live_reads(w) == [], "такт I1 снова читает секрет линка без перемен"
    with w.acts():
        w.slots.rekey(1)
    w.trail.clear()
    w.tick("slots.terms")
    assert _live_reads(w), "смена ключей началась, а такт I1 сверяет по прежнему прочитанному"


def test_the_i1_step_reads_the_link_side_again_once_the_recheck_time_is_out(w):
    w.slot(1)
    w.tick("slots.terms")
    w.trail.clear()
    w.clock.shift(seconds=RECHECK_S - 1)
    w.tick("slots.terms")
    assert _live_reads(w) == [], "такт I1 читает секрет линка раньше срока перепроверки"
    w.clock.shift(seconds=1)
    w.tick("slots.terms")
    assert _live_reads(w), "I1 линка, поправленный руками, такт не перечитал и за час"


def test_the_i1_memory_of_a_removed_slot_goes(w):
    w.slot(1)
    w.slot(2)
    w.tick("slots.terms")
    mem = w.built.api._ctx.parts.rekey._mem.link_i1
    assert set(mem) == {1, 2}
    with w.acts():
        w.slots.remove(2)
    w.tick("slots.terms")
    assert set(mem) == {1}, "прочитанный I1 снятого слота остался в памяти"

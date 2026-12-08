"""Шаг I1 такта живости не читает секрет линка каждые 30 с: прочитанный I1 шлюзовой стороны верен, пока не сменилась
запись смены ключей, заявка, линк или устройство слота; смена записи — читается заново.

Цена ошибки: секрет линка у службы хоста — дважды в минуту на каждый слот в покое; либо смена ключей прошла, а такт
сверяет I1 по прежнему прочитанному и везёт I1 повторно (или не везёт).
"""
from __future__ import annotations


def _live_reads(w):
    return [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]


def test_the_i1_step_reads_the_link_side_again_only_after_a_record_changes(w):
    w.slot(1)
    w.tick("slots.liveness")
    w.trail.clear()
    w.tick("slots.liveness")
    assert _live_reads(w) == [], "такт I1 снова читает секрет линка без перемен"
    with w.acts():
        w.slots.rekey(1)
    w.trail.clear()
    w.tick("slots.liveness")
    assert _live_reads(w), "смена ключей началась, а такт I1 сверяет по прежнему прочитанному"

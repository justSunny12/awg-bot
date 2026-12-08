"""Ключ канала на приветствии заявки замены: заявка и слот стоят на одном линке — шлюзовая сторона читается раз, а не
ради ключа заявки и ещё раз ради ключа слота.

Цена ошибки: секрет линка у службы хоста — дважды на каждое приветствие шлюза в замене.
"""
from __future__ import annotations

from ._make import Session, first_of


def test_a_replace_hello_reads_the_link_side_once(w):
    w.slot(1)
    j = w.issue(kind="replace", slot=1).join
    gw = w.gws[1]
    s = Session(w, gw, 1)
    w.trail.clear()
    first_of(s.send(gw.join_hello(j.id)), "join_eph")
    reads = [a for a in w.trail.of("link.slot_side") if a.get("stage", "live") == "live"]
    assert len(reads) == 1, f"сторона линка прочитана {len(reads)} раз на приветствие: {reads}"

"""`routing.sync`: срез перезапуска резолвера службой хоста (`timeout{why: unit}`) — тот же путь, что отказ.

Цена ошибки: срез, прочитанный как молчание службы хоста, не был бы сказан никогда — зависающий перезапуск
резолвера повторяется каждым тактом и каждый раз срезается снова.
"""
from __future__ import annotations

from ._make import seen as _seen, two as _two

APPLY_FAILED = "evt_regionalRouting_apply_failed"


def test_a_resolver_restart_cut_by_its_term_is_said_once_with_its_code(make):
    w = _two(make)
    w.events("routing").clear()
    w.route.refuse("route.domains_put", "timeout", "unit")
    w.tick("routing.sync")
    w.tick("routing.sync")
    failed = _seen(w, APPLY_FAILED)
    assert [(e.fields["op"], e.fields["reason"]) for e in failed] == [("route.domains_put", "timeout")]

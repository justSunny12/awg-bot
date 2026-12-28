"""Счёт шагов хода (`Run.n`, `Run.total`, поля слова хода): всего — все хосты хода на каждом его шаге.

Цена ошибки: «шаг 1 из 1» посреди хода трёх хостов — главная и слово хода обещают конец, до которого ещё два хоста.
"""
from __future__ import annotations

from ._make import NEWER, VERSION, Gw, accept_apply, upd_ack

JOB = "updates.fleet"


def test_the_total_stays_while_a_gateway_is_back_on_the_new_version_and_has_not_answered(make):
    u = make(Gw(1), Gw(2))
    for tag in (VERSION, NEWER):
        u.p.gh.add(tag)
    accept_apply(u.p)
    u.api.fleet_start("v" + NEWER)
    seen = []

    def count() -> None:
        run = u.api.run()
        seen.append((run.n, run.total))
    for slot in (1, 2):
        u.st.tick(JOB)
        to, cmd = u.p.fleet.words("upd")[-1]
        assert to == slot
        count()
        u.p.fleet.gws[slot].version = NEWER              # новая версия на связи, а ответа «готово» ещё нет
        upd_ack(u.st, slot, cmd, "accepted")
        u.st.tick(JOB)
        count()
        upd_ack(u.st, slot, cmd, "done", version=NEWER)
    count()
    assert seen == [(1, 3), (1, 3), (2, 3), (2, 3), (3, 3)]
    words = [(e.fields["n"], e.fields["total"]) for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "step"]
    assert words and {total for _, total in words} == {3}

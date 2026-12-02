"""Вид коммитов смены ключей линка: переход смены — данные (его ждут обновление флота и копия: «линк занят»);
снятие ушедшего отзыва — счётчики.

Цена ошибки: отказ смены без вопроса даёт коммит «счётчики» — обновление флота ждёт освобождения линков до 30 с,
копия — до 300 с; одиночное снятие очереди отзыва будит шесть тактов сервера, которым нечего делать.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit

from ..join._make import Session, first_of
from .test_failed import _ack
from .test_rekey import _rekey


def _slots(got: list[Commit]) -> list[str]:
    return [c.kind for c in got if "slots" in c.owners]


def test_a_declined_change_without_asking_is_a_data_commit_of_slots(make):
    from ..join._make import I1_LINE
    w = make(server_i1=I1_LINE)
    gw = w.slot(1)
    w.live(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    got = []
    for _ in range(12):
        w.clock.shift(hours=6)
        w.live(1)
        w.tick("slots.liveness")
        got = [m for m in s.read() if m.kind == "link_next"]
        if got:
            break
    assert got and got[0].body.get("auto") == "i1"
    commits: list[Commit] = []
    w.kernel.on_commit(commits.append)
    s.send(_ack(gw, got[0], "declined", "conf"))
    assert w.slots.rekey_state(1).busy is False
    assert DATA in _slots(commits), [(c.kind, sorted(c.owners)) for c in commits]


def test_a_cancel_is_a_data_commit_and_dropping_the_sent_cancel_counters(w):
    gw = w.slot(1)
    s = Session(w, gw, 1)
    s.send(gw.hello())
    with w.acts():
        w.slots.rekey(1)
    assert first_of(s.read(), "link_next") is not None
    commits: list[Commit] = []
    w.kernel.on_commit(commits.append)
    with w.acts():
        w.slots.rekey_cancel(1)
    assert first_of(s.read(), "link_cancel") is not None
    kinds = _slots(commits)
    assert kinds[:1] == [DATA] and kinds[-1:] == [COUNTERS], [(c.kind, sorted(c.owners)) for c in commits]


def test_a_cancel_without_the_gateway_is_a_data_commit(w):
    w.slot(1)
    _rekey(w, 1)
    commits: list[Commit] = []
    w.kernel.on_commit(commits.append)
    with w.acts():
        w.slots.rekey_cancel(1)
    assert DATA in _slots(commits), [(c.kind, sorted(c.owners)) for c in commits]

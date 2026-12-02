"""Файервол после шагов сопряжения: прямой вызов порта `Filter.refresh` — только при выдаче команды подключения
(строго: карантин и порт линка до команды); после смены ключей (`linked`) и возврата линка заявки таблицу сверяет
такт файервола по коммиту «данные» слотов, который идёт после шага службы хоста.

Цена ошибки: без коммита «данные» после шага линка такт файервола не просыпается — карантин заявки или порт
снятого линка держатся до следующего периода; лишний прямой вызов — второй ход сверки (семь вызовов службы хоста)
на каждое действие, а при неудавшемся возврате линка — на каждом такте живости.
"""
from __future__ import annotations

import pytest

from .._fwtrail import data_after, last_link, refreshes, watch
from ._make import Session, code_for, first_of


def _issued(w, kind):
    if kind == "new":
        return w.issue().join
    w.slot(1, w.admin_device("Pi1"))
    return w.issue("replace", 1).join


def _undo_refused(w):
    for op in ("link.slot_join", "link.slot_reset", "link.slot_rollback"):
        w.host_refuse(op, "failed", why="read", detail="DUMMY")


def test_the_command_refreshes_the_firewall_once_after_the_join_is_written(w):
    watch(w, join=1)
    w.issue()
    assert refreshes(w) == 1, "карантин заявки поставлен не одним строгим вызовом"
    at = w.trail.index("filter.refresh")
    written = [a for who, _, a in w.trail.calls[:at] if who == "commit" and a["join"]]
    assert written, "таблицу файервола обновили до записи заявки — карантина в ней нет"


@pytest.mark.parametrize("kind", ["new", "replace"])
def test_linked_leaves_the_firewall_to_its_tick_after_a_data_commit(w, kind):
    j = _issued(w, kind)
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    watch(w, join=1)
    w.trail.clear()
    nxt = first_of(s.read(), "link_next")
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    w.due()
    Session(w, gw, 1).send(gw.hello())
    assert w.slots.join(1).state == "linked"
    at = next(i for i, (who, _, a) in enumerate(w.trail.calls) if who == "commit" and a["join"] == "linked")
    last_link(w, at)
    _, kind_of, a = w.trail.calls[at]
    assert (kind_of, "slots" in a["owners"]) == ("data", True), \
        f"запись `linked` — не коммит «данные» слотов ({kind_of}, {a['owners']}): такт файервола не проснётся"
    assert refreshes(w) == 0, "карантин после смены ключей снят прямым вызовом, а не тактом"


@pytest.mark.parametrize("kind", ["new", "replace"])
def test_a_cancel_leaves_the_firewall_to_its_tick_after_a_data_commit(w, kind):
    j = _issued(w, kind)
    watch(w)
    w.trail.clear()
    with w.acts():
        got = w.slots.join_cancel(1, j.id)
    assert got.revert.ok is True
    assert data_after(w, last_link(w)), "после возврата линка нет коммита «данные» слотов"
    assert refreshes(w) == 0, "после отмены файервол сверен прямым вызовом, а не тактом"


def test_a_refused_revert_leaves_the_firewall_to_its_tick(w):
    j = w.issue().join
    _undo_refused(w)
    watch(w)
    w.trail.clear()
    with w.acts():
        got = w.slots.join_cancel(1, j.id)
    assert got.revert.ok is False
    assert data_after(w, last_link(w)), "после отказавшего возврата линка нет коммита «данные» слотов"
    w.tick("slots.liveness")
    w.tick("slots.liveness")
    assert refreshes(w) == 0, "при неудавшемся возврате файервол сверяется прямым вызовом на каждом такте"

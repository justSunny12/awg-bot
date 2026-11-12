"""Открытие по журналу делит события двух хранилищ по правилу эпох поштучно, а сторону события при
приёме определяет по его эпохе (util/rsvjrn/opener.py: `epoch_at`, `_line`, `_guest_epochs`).

- На каждый номер после снимка главная та эпоха, что началась не позже него: событие основы — в
  историю, если его эпоха свой номер держит; запись гостя — в хвост, если её номер не раньше начала
  эпохи выше её. События основы эпохи выше гостевой после её событий ниже гостевой — история, номера
  между ними держат записи гостя. Правило то же, что у досылки резерва (`_keep_need_epoch`).
- Событие эпохи гостя — событие гостя, каким бы хранилищем оно ни пришло: досланная основой история
  линии (применённые ею события гостя) применяется правилом приёма гостя — потерь нет; событие основы,
  которое приём не пускает, — по-прежнему потеря.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: подтверждённые резервом решения основы не ложатся в базу гостя, а записи гостя, которые
по правилу его хвост, ложатся историей; администратор получает «база развёрнута с частичной потерей
журнала», когда ничего не потеряно.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn import event, opener
from awgbot.util.rsvjrn.apply import Event
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, interleaved, reopen

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def test_the_open_takes_events_by_the_epoch_holding_each_number(duo):
    lay = interleaved(duo)
    s, m, cid = lay["S"], lay["m"], lay["cid"]
    res = duo.open_guest(button=False)
    assert (res.fork, res.events, res.guest_events, res.base_tail, res.guest_tail) == (s + 10, 5, 5, 5, 3), res
    assert res.epoch == m + 4 and res.lost == 0, res
    with duo.as_guest():
        assert duo.gdb.get_client(cid).name == f"Имя-{m + 3}-{s + 10}", "события эпохи выше гостевой не в базе"
        tail = duo.gdb.jrn_tail_rows(("open",))
        assert [(x.e, x.i) for x in tail] == [(m + 2, i) for i in range(s + 6, s + 9)], tail
        mine = duo.gdb.jrn_events_after(s, 100)
        assert [(x.e, x.i) for x in mine] == [(m + 2, i) for i in range(s + 1, s + 6)] + \
            [(m + 3, i) for i in range(s + 6, s + 11)], [(x.e, x.i) for x in mine]


@pytest.mark.parametrize("starts, frm", [
    ([{5: 101, 7: 106}, {6: 101}], 100), ([{5: 101, 7: 106}, {6: 101}], 101), ([{5: 101, 7: 106}, {6: 101}], 105),
    ([{5: 101, 7: 106}, {6: 101}], 106), ([{5: 101, 7: 106}, {6: 101}], 200), ([{3: 10}], 9), ([{3: 10}], 10),
    ([{}, {}], 1), ([{2: 5, 4: 20}, {3: 5, 9: 40}], 39), ([{2: 5, 4: 20}, {3: 5, 9: 40}], 40),
])
def test_the_open_rule_is_the_rule_of_the_reserve_resend(duo, starts, frm):
    merged: dict[int, int] = {}
    for got in starts:
        for e, n in got.items():
            merged[e] = min(merged.get(e, n), n)
    assert opener.epoch_at(frm, merged) == duo.b._keep_need_epoch(frm, *starts)


def _history_event(e: int, i: int, cid: int) -> Event:
    return Event(i=i, e=e, t="clients_histories", op="I", k={"id": 900000 + i},
                 c={"client_id": cid, "name": "Иван", "reason": "DUMMY", "archived_at": "2026-11-10T10:00:00+03:00"},
                 at="2026-11-10T10:00:00.000+00:00")


def test_the_resent_history_of_the_line_is_the_guests_and_is_not_a_loss(duo):
    """После следования основа досылает резерву применённые события гостя: открытие по такому
    хранилищу применяет их правилом приёма гостя — история на месте, потерь ноль."""
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    with duo.as_guest():
        fork = int(duo.gdb.jrn_meta()["fork_i"])
        duo.gdb.archive_client_snapshot(cid, "DUMMY")
        duo.g.guest_jrn_tick()                                 # записи гостя — на его диске
        g_e = int(duo.gdb.jrn_meta()["epoch"])
        evs = duo.gdb.jrn_events_after(fork, 100, epoch=g_e)
        hist_rows = duo.gdb._connection().execute("SELECT COUNT(*) FROM clients_histories").fetchone()[0]
    assert [x for x in evs if x.t == "clients_histories"], "условие: правка гостя пишет историю"
    duo.b_keep.append_events([event.seal_event(duo.a.reserve_k(), duo.line, x) for x in evs])
    res = reopen(duo)
    assert res.lost == 0, res
    with duo.as_guest():
        got = duo.gdb._connection().execute("SELECT COUNT(*) FROM clients_histories").fetchone()[0]
    assert got == hist_rows, "история, досланная основой, не применена"


def test_an_event_of_the_primary_its_intake_refuses_is_still_a_loss(duo):
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    last, m = duo.a.db.jrn_last_i(), int(duo.a.db.jrn_meta()["epoch"])
    duo.b_keep.append_events([event.seal_event(duo.a.reserve_k(), duo.line, _history_event(m, last + 1, cid))])
    res = duo.open_guest(button=False)
    assert res.lost == 1, res

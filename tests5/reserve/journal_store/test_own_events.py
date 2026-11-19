"""Свои события держателя: номера, чтение после номера, подтверждение, захват, барьер «на диск».

Цена ошибки: номер события, выданный повторно, — вторая сторона считает новое решение повтором и не применяет его,
базы расходятся молча; чтение без предела отдаёт паре весь журнал одним словом; подтверждённые события не уходят —
журнал растёт без конца и уезжает второй раз; выключенный захват оставляет накопленное — после нового сопряжения
второй стороне едут решения прошлой пары; барьер «на диск» оставляет соединение под FULL — опрос платит fsync.
"""
from __future__ import annotations

import json

from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow
from awgbot.agent.traffic.model import DeltasApplied

from ._make import Jst, holding, sync_level


def _decide(j: Jst, *names: str) -> None:
    for name in names:
        j.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))


def test_each_decision_gets_the_next_number_under_the_current_epoch(main):
    holding(main)
    start = main.store.last_i()
    _decide(main, "a", "b", "c")
    got = main.events(start)
    e = main.meta().epoch
    assert [ev.i for ev in got] == [start + 1, start + 2, start + 3], got
    assert {ev.e for ev in got} == {e} and {ev.t for ev in got} == {"toy_dec"}
    assert main.store.last_i() == start + 3


def test_an_insert_update_and_delete_are_events_with_their_images(main):
    holding(main)
    start = main.store.last_i()
    main.write("INSERT INTO toy_dec (id, name) VALUES (1, 'alpha')")
    main.write("UPDATE toy_dec SET name = 'beta' WHERE id = 1")
    main.write("DELETE FROM toy_dec WHERE id = 1")
    ins, upd, dele = main.events(start)
    assert (ins.op, upd.op, dele.op) == ("I", "U", "D")
    assert ins.c is not None and json.loads(ins.c).get("name") == "alpha", ins
    assert upd.c is not None and json.loads(upd.c).get("name") == "beta", upd
    assert upd.o is not None and json.loads(upd.o).get("name") == "alpha", "правка без прежнего значения"
    assert all(ev.at for ev in (ins, upd, dele)), "у события нет момента решения"
    assert json.loads(ins.k) == json.loads(upd.k) == json.loads(dele.k), "ключ одной строки у событий разный"


def test_first_i_is_the_smallest_number_in_the_journal_and_zero_when_empty(main):
    holding(main)
    assert main.store.first_i() == 0, "в журнале новой базы есть события"
    start = main.store.last_i()
    _decide(main, "a", "b")
    assert main.store.first_i() == start + 1
    main.store.acked_put(start + 1)
    assert main.store.first_i() == start + 2
    main.store.acked_put(start + 2)
    assert main.store.first_i() == 0, "пустой журнал — 0"


def test_acked_events_leave_and_the_number_is_never_reused(main):
    holding(main)
    _decide(main, "a", "b")
    last = main.store.last_i()
    main.store.acked_put(last)
    assert main.events() == () and main.meta().acked == last
    _decide(main, "c")
    assert [ev.i for ev in main.events()] == [last + 1], "номер после подтверждения выдан повторно"


def test_acked_without_drop_keeps_the_events(main):
    holding(main)
    _decide(main, "a", "b")
    want = main.events()
    main.store.acked_put(want[0].i, drop=False)
    assert main.meta().acked == want[0].i
    assert main.events() == want, "drop=False снял события"


def test_events_after_respects_the_limit_and_the_order(main):
    holding(main)
    start = main.store.last_i()
    _decide(main, *"abcde")
    got = main.store.events_after(start + 1, 2)
    assert [ev.i for ev in got] == [start + 2, start + 3], got
    assert main.store.events_after(start + 5) == ()


def test_events_after_by_epoch_gives_only_that_epoch(main):
    holding(main)
    start = main.store.last_i()
    _decide(main, "old")
    old_e = main.meta().epoch
    with main.tx() as cur:
        main.store.pass_(cur, holder="peer", role="following", why="back", fork=start, keep_own=True)
    with main.tx() as cur:
        main.store.pass_(cur, holder="self", role="holder", why="home")
    new_e = main.meta().epoch
    _decide(main, "new")
    assert [ev.e for ev in main.store.events_after(start, epoch=new_e)] == [new_e], "чужая эпоха в выборке"
    assert [ev.e for ev in main.store.events_after(start, epoch=old_e)] == [old_e]


def test_bump_makes_the_next_event_take_the_number_after_it(main):
    """У второй стороны номера дальше моих (пропало питание) — новое событие не займёт её номер."""
    holding(main)
    start = main.store.last_i()
    main.store.bump(start + 40)
    _decide(main, "a")
    assert [ev.i for ev in main.events(start)] == [start + 41]


def test_capture_put_reports_a_change_only_once(main):
    main.store.capture_put(False)                          # исходное состояние свежей базы договор не называет
    assert main.store.capture_put(True) is True
    assert main.store.capture_put(True) is False, "повтор — не смена"
    assert main.meta().capture is True
    assert main.store.capture_put(False) is True
    assert main.store.capture_put(False) is False
    assert main.meta().capture is False


def test_capture_off_drops_what_was_gathered_and_writes_no_events(main):
    """Удаление пары: накопленное прошлой паре не едет следующей."""
    holding(main)
    _decide(main, "a", "b")
    last = main.store.last_i()
    main.store.capture_put(False)
    assert main.events() == () and main.store.first_i() == 0, "выключение захвата оставило события"
    _decide(main, "c")
    assert main.events() == (), "без захвата решение стало событием"
    main.store.capture_put(True)
    _decide(main, "d")
    assert [ev.i for ev in main.events()] == [last + 1], "номер после выключения захвата выдан повторно"


def test_durable_changes_nothing_and_leaves_normal_sync(main):
    holding(main)
    _decide(main, "a")
    m, evs = main.meta(), main.events()
    main.store.durable()
    assert (main.meta(), main.events()) == (m, evs), "барьер «на диск» изменил журнал"
    assert sync_level(main.kernel) == 1, "после барьера соединение под FULL"


def test_a_new_departure_starts_the_batch_count_of_the_clone_again(main):
    """Счёт пачек клона после нового отъезда — с начала: иначе первые пачки нового отъезда отвергаются повтором.
    (Приём пачки — `counts_apply`, тело второй половины хранилища.)"""
    holding(main)
    main.counters.answer("deltas_apply", DeltasApplied(rows=1))
    host = f"{main.store.line() or 'line'}:b"[:24]
    batch = CntBatch(host=host, bn=1, s0=0, s1=1,
                     rows=(CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=0, rf_tx=0, hs=None),))
    assert main.store.counts_apply(batch) is True
    assert main.store.counts_apply(batch) is False, "условие: повтор отвергается"
    main.store.seen_reset(host)
    assert main.store.counts_apply(batch) is True, "после нового отъезда первая пачка отвергнута повтором"

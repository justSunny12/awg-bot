"""Счётчики журнала: дельты опроса (`counts_note`), операции держателя над счётчиками (`counter_op`), пачки к отправке
(`counts_out`, `counts_acked`, `counts_cover`, `counts_raise`, `counts_bn`) и приём пачек второй стороны
(`counts_apply`).

Цена ошибки: дельта, пережившая откат опроса, — вторая сторона складывает трафик, которого не было; пачка, повторённая
не теми же строками, — получатель отбрасывает её повтором по номеру и теряет новые строки или складывает старые
дважды; новая пачка до подтверждения прежней — разрыв номеров у получателя; строки, учтённые снимком, отправленные
ещё раз, — трафик гостя удваивается; номер пачек, не поднятый до номера получателя, — все следующие пачки отвергаются
повтором; пачка, сложенная дважды, — лимиты пользователей срабатывают раньше срока; принятая пачка, отправленная
обратно эхом, — трафик растёт на обеих сторонах без конца; сброс месяца у следующего мимо запрета — два писателя
решения о сбросе.
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow
from awgbot.agent.traffic.model import Delta, DeltasApplied
from awgbot.proto.types import Moment

from ._make import Jst, following, holding
from ._make2 import make2, rebuild, reset_month

HS1 = "2026-11-19T10:00:00+00:00"
HS2 = "2026-11-19T10:05:00+00:00"


def _epoch_s(at: str) -> int:
    return int(datetime.fromisoformat(at).timestamp())


def _d(device: int, rx: int = 10, tx: int = 20, rf_rx: int = 0, rf_tx: int = 0, hs: str | None = None) -> Delta:
    return Delta(device=device, rx=rx, tx=tx, rf_rx=rf_rx, rf_tx=rf_tx,
                 handshake=Moment(hs) if hs is not None else None)


def _note(j: Jst, *rows: Delta) -> None:
    with j.tx() as cur:
        j.store.counts_note(cur, list(rows))


def _host(j: Jst, side: str = "a") -> str:
    return f"{j.store.line()}:{side}"


def _by_device(batch: CntBatch) -> dict[int, tuple[int, int, int, int, int | None]]:
    return {r.device: (r.rx, r.tx, r.rf_rx, r.rf_tx, r.hs) for r in batch.rows}


@pytest.fixture
def cnt(tmp_path) -> Jst:
    return make2(tmp_path, "cnt")


# ── counts_note ──────────────────────────────────────────────────────────────

def test_noted_deltas_go_out_as_one_batch_folded_by_device(cnt):
    """Свёртка по устройству за месяц: приросты складываются, рукопожатие — наибольшее."""
    holding(cnt)
    _note(cnt, _d(1, rx=10, tx=20, rf_rx=1, rf_tx=2, hs=HS1), _d(2, rx=7, tx=8))
    _note(cnt, _d(1, rx=5, tx=6, rf_rx=3, rf_tx=4, hs=HS2))
    batch = cnt.store.counts_out(_host(cnt))
    assert batch is not None, "дельты опроса не дали пачки"
    assert batch.host == _host(cnt), batch
    assert _by_device(batch) == {1: (15, 26, 4, 6, _epoch_s(HS2)), 2: (7, 8, 0, 0, None)}, batch
    assert len(batch.rows) == 2, "дельты одного устройства за месяц не свёрнуты в одну строку"
    assert all(len(r.month) == 7 and r.month[4] == "-" for r in batch.rows), "метка месяца не «ГГГГ-ММ»"
    assert batch.s1 > batch.s0, batch


def test_noted_deltas_roll_back_with_the_callers_transaction(cnt):
    holding(cnt)
    with pytest.raises(RuntimeError):
        with cnt.tx() as cur:
            cnt.store.counts_note(cur, [_d(1)])
            raise RuntimeError("опрос сорвался")
    assert cnt.store.counts_out(_host(cnt)) is None, "дельта пережила откат транзакции опроса"


def test_without_capture_noted_deltas_are_nothing(cnt):
    assert cnt.meta().capture is False, "условие: свежая база без захвата"
    _note(cnt, _d(1))
    assert cnt.store.counts_out(_host(cnt)) is None, "без захвата дельты легли к отправке"


def test_deltas_noted_inside_an_apply_are_nothing(cnt):
    """Запись под отметкой применения (запись о самой паре у следующего) — не свои дельты."""
    following(cnt)
    with cnt.store.aside() as cur:
        cnt.store.counts_note(cur, [_d(1)])
    assert cnt.store.counts_out(_host(cnt)) is None, "дельты под отметкой применения легли к отправке"


def test_the_follower_notes_its_own_deltas(cnt):
    """Счётчики пишет каждая сторона: у следующего дельты опроса не запрещены и едут держателю."""
    following(cnt)
    _note(cnt, _d(3, rx=1, tx=1))
    batch = cnt.store.counts_out(_host(cnt, "b"))
    assert batch is not None and _by_device(batch) == {3: (1, 1, 0, 0, None)}, batch


# ── counter_op ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op,args", [
    ("month", {"month": "2026-11"}),
    ("period", {"client_id": 3}),
    ("tmerge", {"src": 4, "dst": 5}),
])
def test_a_counter_operation_of_the_holder_is_an_event_with_its_arguments(cnt, op, args):
    holding(cnt)
    start = cnt.store.last_i()
    with cnt.tx() as cur:
        cnt.store.counter_op(cur, op, args)
    (ev,) = cnt.events(start)
    assert (ev.i, ev.e, ev.op) == (start + 1, cnt.meta().epoch, op), ev
    assert json.loads(ev.k) == args, "аргументы операции не в ключе события"


def test_a_counter_operation_rolls_back_with_the_callers_transaction(cnt):
    holding(cnt)
    start = cnt.store.last_i()
    with pytest.raises(RuntimeError):
        with cnt.tx() as cur:
            cnt.store.counter_op(cur, "month", {"month": "2026-11"})
            raise RuntimeError("сброс сорвался")
    assert cnt.events(start) == () and cnt.store.last_i() == start, "событие сброса пережило откат"


def test_a_counter_operation_of_the_follower_outside_an_apply_is_write_held(cnt):
    following(cnt)
    last = cnt.store.last_i()
    with pytest.raises(WriteHeld):
        with cnt.tx() as cur:
            cnt.store.counter_op(cur, "month", {"month": "2026-11"})
    assert cnt.events() == () and cnt.store.last_i() == last, "отвергнутый сброс оставил событие"


def test_a_counter_operation_without_capture_is_no_event(cnt):
    assert cnt.meta().capture is False, "условие: свежая база без захвата"
    with cnt.tx() as cur:
        cnt.store.counter_op(cur, "period", {"client_id": 3})
    assert cnt.events() == () and cnt.store.last_i() == 0, "без захвата сброс стал событием"


# ── counts_out / counts_acked / counts_bn ────────────────────────────────────

def test_an_unconfirmed_batch_is_repeated_with_the_same_rows_and_new_rows_wait(cnt):
    holding(cnt)
    _note(cnt, _d(1, rx=10))
    first = cnt.store.counts_out(_host(cnt))
    assert first is not None
    assert cnt.store.counts_bn() == first.bn, "номер выданной пачки не записан"
    _note(cnt, _d(2, rx=99))
    assert cnt.store.counts_out(_host(cnt)) == first, "неподтверждённая пачка повторена не теми же строками"
    assert cnt.store.counts_bn() == first.bn, "повтор пачки выдал новый номер"


def test_the_next_batch_comes_after_the_ack_with_the_next_number_and_only_new_rows(cnt):
    holding(cnt)
    _note(cnt, _d(1, rx=10))
    first = cnt.store.counts_out(_host(cnt))
    assert first is not None
    _note(cnt, _d(2, rx=99))
    assert cnt.store.counts_acked(first.bn) is True
    second = cnt.store.counts_out(_host(cnt))
    assert second is not None
    assert (second.bn, second.s0) == (first.bn + 1, first.s1), "номера пачек не подряд или строки не после прежней"
    assert _by_device(second) == {2: (99, 20, 0, 0, None)}, "в новой пачке строки подтверждённой"


def test_nothing_to_send_is_none(cnt):
    holding(cnt)
    assert cnt.store.counts_out(_host(cnt)) is None
    _note(cnt, _d(1))
    batch = cnt.store.counts_out(_host(cnt))
    assert batch is not None and cnt.store.counts_acked(batch.bn) is True
    assert cnt.store.counts_out(_host(cnt)) is None, "после подтверждения последней пачки — снова она же"


def test_an_ack_of_another_batch_is_false_and_keeps_the_pending_one(cnt):
    holding(cnt)
    _note(cnt, _d(1))
    batch = cnt.store.counts_out(_host(cnt))
    assert batch is not None
    assert cnt.store.counts_acked(batch.bn + 1) is False, "подтверждение чужого номера принято"
    assert cnt.store.counts_acked(batch.bn - 1) is False, "подтверждение прежнего номера принято"
    assert cnt.store.counts_out(_host(cnt)) == batch, "чужое подтверждение сняло неподтверждённую пачку"


def test_the_batch_state_survives_a_rebuild_over_the_same_base(cnt):
    holding(cnt)
    _note(cnt, _d(1, rx=10))
    first = cnt.store.counts_out(_host(cnt))
    assert first is not None
    again = rebuild(cnt)
    assert again.store.counts_out(_host(again)) == first, "после перезапуска неподтверждённая пачка другая"
    assert again.store.counts_bn() == first.bn
    assert again.store.counts_acked(first.bn) is True
    _note(again, _d(2))
    nxt = again.store.counts_out(_host(again))
    assert nxt is not None and nxt.bn == first.bn + 1, "после перезапуска номер пачек начат заново"


# ── counts_cover / counts_raise ──────────────────────────────────────────────

def test_rows_and_batches_covered_by_a_snapshot_are_not_sent_again(cnt):
    holding(cnt)
    _note(cnt, _d(1, rx=10), _d(2, rx=20))
    pending = cnt.store.counts_out(_host(cnt))
    assert pending is not None
    cnt.store.counts_cover(pending.s1, pending.bn)
    assert cnt.store.counts_out(_host(cnt)) is None, "строки и пачка, учтённые снимком, едут ещё раз"
    _note(cnt, _d(3, rx=30))
    nxt = cnt.store.counts_out(_host(cnt))
    assert nxt is not None
    assert nxt.bn == pending.bn + 1 and nxt.s0 >= pending.s1, nxt
    assert _by_device(nxt) == {3: (30, 20, 0, 0, None)}, "в пачке после снимка — строки, учтённые снимком"


def test_raising_the_batch_number_continues_from_the_receivers_number(cnt):
    holding(cnt)
    cnt.store.counts_raise(40)
    assert cnt.store.counts_bn() == 40
    _note(cnt, _d(1))
    batch = cnt.store.counts_out(_host(cnt))
    assert batch is not None and batch.bn == 41, "после подъёма номер пачки не от номера получателя"


def test_raising_to_a_smaller_number_does_not_lower_the_count(cnt):
    """Номер пачки не переиспользуется: «у получателя больше» — только вверх."""
    holding(cnt)
    cnt.store.counts_raise(40)
    cnt.store.counts_raise(5)
    assert cnt.store.counts_bn() == 40, "номер пачек опустился"


# ── counts_apply ─────────────────────────────────────────────────────────────

def _batch(host: str, bn: int, *rows: CntRow, s0: int | None = None, s1: int | None = None) -> CntBatch:
    rows = rows or (CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=1, rf_tx=2, hs=None),)
    return CntBatch(host=host, bn=bn, s0=bn - 1 if s0 is None else s0, s1=bn if s1 is None else s1, rows=rows)


def test_a_batch_is_added_through_the_counters_port_once(cnt):
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=2))
    hs = _epoch_s(HS1)
    batch = _batch(_host(cnt, "b"), 1,
                   CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=1, rf_tx=2, hs=hs),
                   CntRow(month="2026-11", device=2, rx=3, tx=4, rf_rx=0, rf_tx=0, hs=None))
    assert cnt.store.counts_apply(batch) is True
    (call,) = cnt.counters.calls_of("deltas_apply")
    got = {d.device: (d.rx, d.tx, d.rf_rx, d.rf_tx) for d in call["batch"]}
    assert got == {1: (10, 20, 1, 2), 2: (3, 4, 0, 0)}, "строки пачки дошли до счётчиков не те"
    hs_of = {d.device: d.handshake for d in call["batch"]}
    assert hs_of[2] is None, "рукопожатия не было, а дельта его несёт"
    assert hs_of[1] is not None and int(datetime.fromisoformat(hs_of[1]).timestamp()) == hs, hs_of
    assert cnt.store.counts_apply(batch) is False, "повтор пачки не отвергнут"
    assert len(cnt.counters.calls_of("deltas_apply")) == 1, "повтор пачки сложен второй раз"


def test_a_batch_after_a_gap_is_taken_and_an_older_number_after_it_is_a_repeat(cnt):
    """Номер больше принятого — сложить; меньше принятого — повтор, даже если раньше его не было."""
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    host = _host(cnt, "b")
    assert cnt.store.counts_apply(_batch(host, 1)) is True
    assert cnt.store.counts_apply(_batch(host, 5)) is True, "пачка после разрыва номеров отвергнута"
    assert cnt.store.counts_apply(_batch(host, 3)) is False, "пачка с номером меньше принятого сложена"
    assert len(cnt.counters.calls_of("deltas_apply")) == 2


def test_hosts_count_their_batches_apart(cnt):
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    assert cnt.store.counts_apply(_batch("aaaa:b", 1)) is True
    assert cnt.store.counts_apply(_batch("bbbb:b", 1)) is True, "пачка второго хоста отвергнута номером первого"


def test_a_batch_of_a_month_newer_than_the_receivers_reset_is_none_and_not_marked(cnt):
    """Событие сброса ещё не доехало: пачка не сложена и не отмечена — отправитель повторит, после сброса она ляжет."""
    holding(cnt)
    reset_month(cnt, "2026-10")
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    batch = _batch(_host(cnt, "b"), 1)                    # строки месяца 2026-11
    assert cnt.store.counts_apply(batch) is None
    assert cnt.counters.calls_of("deltas_apply") == [], "пачка новее сброса сложена"
    reset_month(cnt, "2026-11")
    assert cnt.store.counts_apply(batch) is True, "пачка, не сложенная до сброса, отмечена принятой"


def test_the_rows_of_a_batch_go_to_the_port_month_by_month_with_their_month(cnt):
    """Строки прошлого месяца — портом со своим месяцем (их кладёт в архив `traffic`), а не нынешним."""
    holding(cnt)
    reset_month(cnt, "2026-11")
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    batch = _batch(_host(cnt, "b"), 1,
                   CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=0, rf_tx=0),
                   CntRow(month="2026-10", device=2, rx=3, tx=4, rf_rx=0, rf_tx=0))
    assert cnt.store.counts_apply(batch) is True
    got = [(c["month"], [d.device for d in c["batch"]]) for c in cnt.counters.calls_of("deltas_apply")]
    assert got == [("2026-10", [2]), ("2026-11", [1])], "строки пачки ушли порту не своим месяцем"


def test_the_receiver_does_not_check_the_row_range_of_a_batch(cnt):
    """Диапазон строк пачку собирающего отправителя получатель не сверяет: пачка ложится по номеру."""
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    assert cnt.store.counts_apply(_batch(_host(cnt, "b"), 2, s0=5, s1=1)) is True
    assert len(cnt.counters.calls_of("deltas_apply")) == 1


def test_batch_number_zero_is_taken_once_and_then_a_repeat(cnt):
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    host = _host(cnt, "b")
    assert cnt.store.counts_apply(_batch(host, 0, s0=0, s1=1)) is True, "первая пачка хоста с номером 0 отвергнута"
    assert cnt.store.counts_apply(_batch(host, 0, s0=0, s1=1)) is False, "пачка 0 сложена второй раз"
    assert len(cnt.counters.calls_of("deltas_apply")) == 1


def test_a_failed_port_leaves_the_batch_not_taken(cnt):
    """Одна транзакция: отказ порта — наружу, номер пачки не принят, повтор складывает."""
    holding(cnt)
    batch = _batch(_host(cnt, "b"), 1)
    cnt.counters.raises("deltas_apply", RuntimeError("счётчики не записаны"))
    with pytest.raises(RuntimeError):
        cnt.store.counts_apply(batch)
    cnt.counters.reset("deltas_apply").answer("deltas_apply", DeltasApplied(rows=1))
    assert cnt.store.counts_apply(batch) is True, "после отказа счётчиков пачка считается принятой"


def test_taken_batches_survive_a_rebuild_over_the_same_base(cnt):
    holding(cnt)
    cnt.counters.answer("deltas_apply", DeltasApplied(rows=1))
    batch = _batch(_host(cnt, "b"), 1)
    assert cnt.store.counts_apply(batch) is True
    again = rebuild(cnt)
    again.counters.answer("deltas_apply", DeltasApplied(rows=1))
    assert again.store.counts_apply(batch) is False, "после перезапуска принятая пачка сложена ещё раз"
    assert again.counters.calls_of("deltas_apply") == []


def test_deltas_noted_while_a_batch_is_applied_are_not_echoed_back(cnt):
    """Счётчики, сложенные из пачки второй стороны, зовут обратно `noted` — эхом к ней они не едут."""
    holding(cnt)

    def echo(batch, month):
        cnt.store.counts_note(cnt.kernel.conn().cursor(), list(batch))
        return DeltasApplied(rows=len(batch))

    cnt.counters.answer_with("deltas_apply", echo)
    assert cnt.store.counts_apply(_batch(_host(cnt, "b"), 1)) is True
    assert cnt.store.counts_out(_host(cnt)) is None, "принятая пачка поехала обратно эхом"

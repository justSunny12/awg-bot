"""Свойства первой половины хранилища, которые видны только через вторую: хвост старой эпохи (`tail_finalize`),
применение событий держателя (`apply`), перенос хвоста (`rebase`) и приём пачек счётчиков (`counts_apply`).

Цена ошибки: уступка эпохи, затёршая неперенесённый хвост к отправке, — решения гостя, сделанные до возврата ему
права записи, пропадают молча; возврат права записи с откатом хвоста не той же транзакцией — хвост откачен с
точкой, которую держатель не примет; точка, переставленная поверх применённого, — события держателя применяются
второй раз или пропускаются; моменты подтверждённых решений, не сохранённые при подтверждении, — перенос чужого
хвоста отдаёт победу более раннему решению; счёт пачек клона, не начатый заново после нового отъезда, — первые
пачки нового отъезда отвергаются повтором.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow, JrnEvent, TailClash
from awgbot.agent.traffic.model import DeltasApplied
from awgbot.proto.types import Moment

from ._make import Jst, following, holding

pytestmark = pytest.mark.skip(reason="вторая половина хранилища")


def _decide(j: Jst, *names: str) -> None:
    for name in names:
        j.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))


def test_yielding_the_epoch_over_an_unmoved_tail_to_send_is_a_wait_clash(guest):
    """Гость после возврата права записи ещё не перенёс откаченный хвост, а номера с точки уже заняли его новые
    решения: уступка эпохи заменила бы строки хвоста."""
    holding(guest)
    _decide(guest, "a", "b")
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="yield", fork=0)
    with guest.tx() as cur:
        guest.store.tail_finalize(cur, fork=0, cut=None, e=guest.meta().epoch)
    assert [ev.i for ev in guest.store.tail_rows(("wait",))] == [1, 2], "условие: хвост к отправке"
    with guest.tx() as cur:
        guest.store.rearm(cur, why="button")
    _decide(guest, "c")
    before = guest.meta()
    with pytest.raises(TailClash) as e:
        with guest.tx() as cur:
            guest.store.pass_(cur, holder="peer", role="following", why="yield")
    assert e.value.why == "wait_clash"
    assert guest.meta() == before


def test_rearm_with_finalize_at_rolls_the_held_tail_back_in_the_same_transaction(guest):
    holding(guest)
    _decide(guest, "a")
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="yield", fork=0)
    with guest.tx() as cur:
        got = guest.store.rearm(cur, why="button", finalize_at=0)
    assert got.finalized == 1, got
    assert guest.store.tail_held() is False, "отложенный хвост остался отложенным"


def test_rearm_with_finalize_at_rolled_back_keeps_the_tail_held(guest):
    holding(guest)
    _decide(guest, "a")
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="yield", fork=0)
    before = guest.meta()
    with pytest.raises(RuntimeError):
        with guest.tx() as cur:
            guest.store.rearm(cur, why="button", finalize_at=0)
            raise RuntimeError("переход сорвался")
    assert guest.meta() == before and guest.store.tail_held() is True


def test_repoint_after_something_was_applied_is_false(main):
    following(main, fork=0)
    e = main.meta().epoch
    main.store.apply([JrnEvent(i=1, e=e, t="toy_dec", op="I", k='{"id": 1}', c='{"name": "x"}',
                               at="2026-11-19T10:00:00+00:00")], from_guest=False)
    before = main.meta()
    assert before.applied == 1, "условие: применено"
    with main.tx() as cur:
        assert main.store.repoint(cur, 5, why="fresh_st") is False
    assert main.meta() == before


def test_acked_decisions_keep_their_moments_for_the_later_decision_rule(main):
    """Подтверждённые события уходят, а их моменты остаются: более раннее решение хвоста не побеждает."""
    holding(main)
    main.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    main.write("UPDATE toy_dec SET name = 'b' WHERE id = 1")
    main.store.acked_put(main.store.last_i())
    assert main.events() == (), "условие: подтверждённые ушли"
    tail = JrnEvent(i=99, e=0, t="toy_dec", op="U", k='{"id": 1}', c='{"name": "tail"}', o='{"name": "a"}',
                    at="2000-01-01T00:00:00+00:00")
    with main.tx() as cur:
        report = main.store.rebase(cur, [tail], from_guest=True, now=Moment("2026-11-19T10:00:00+00:00"))
    assert [r[1] for r in main.rows("toy_dec")] == ["b"], "более раннее решение хвоста победило"
    assert [(d.kind, d.won) for d in report.disputed] == [("column", "holder")], report


def test_a_new_departure_starts_the_batch_count_of_the_clone_again(main):
    holding(main)
    main.counters.answer("deltas_apply", DeltasApplied(rows=1))
    host = f"{main.store.line() or 'line'}:b"[:24]
    batch = CntBatch(host=host, bn=1, s0=0, s1=1,
                     rows=(CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=0, rf_tx=0, hs=None),))
    assert main.store.counts_apply(batch) is True
    assert main.store.counts_apply(batch) is False, "условие: повтор отвергается"
    main.store.seen_reset(host)
    assert main.store.counts_apply(batch) is True, "после нового отъезда первая пачка отвергнута повтором"
    assert len(main.counters.calls_of("deltas_apply")) == 2, "пачка сложена не портом счётчиков"

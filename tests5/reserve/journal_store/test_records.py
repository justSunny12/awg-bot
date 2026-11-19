"""Запечатка записей журнала под `K` (`records()`): событие и пачка счётчиков, заголовок без ключа, деление слова.

Цена ошибки: запись, открывшаяся чужим ключом или с чужой линией, — резерв применяет события другой пары;
порча шифротекста, принятая за событие, — процесс открытия собирает базу гостя из мусора; заголовок, который
нельзя прочесть без ключа, — резерв не может отрезать сегменты по номерам, не зная `K`; длина шифротекста по
размеру события — по объёму слова видно, какое решение принято.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow, JrnEvent, RecordBroken

K = b"\xab" * 32
K2 = b"\xcd" * 32
LINE = "0a1b2c3d4e5f6a7b"
OTHER = "7b6a5f4e3d2c1b0a"
AT = "2026-11-19T10:00:00+03:00"


def ev(i: int = 1, e: int = 7, name: str = "x") -> JrnEvent:
    return JrnEvent(i=i, e=e, t="toy_dec", op="U", k='{"id": 1}', c='{"name": "%s"}' % name,
                    o='{"name": "y"}', at=AT)


def batch(bn: int = 1, side: str = "a") -> CntBatch:
    return CntBatch(host=f"{LINE}:{side}", bn=bn, s0=bn - 1, s1=bn,
                    rows=(CntRow(month="2026-11", device=1, rx=10, tx=20, rf_rx=1, rf_tx=2, hs=1763535600),))


@pytest.fixture
def rec(main):
    return main.store.records()


def test_an_event_opens_back_whole_with_the_same_key_and_line(rec):
    raw = rec.seal_event(K, LINE, ev())
    assert rec.open_event(K, raw, LINE) == ev()
    assert rec.open_event(K, raw) == ev(), "без названной линии запись не открылась"


def test_the_header_is_readable_without_the_key(rec):
    assert rec.head(rec.seal_event(K, LINE, ev(i=12, e=5))) == ("E", LINE, 5, 12)
    assert rec.head(rec.seal_event(K, LINE, ev(i=12, e=5), tail=True))[0] == "T"


def test_a_foreign_key_does_not_open_the_event(rec):
    raw = rec.seal_event(K, LINE, ev())
    with pytest.raises(RecordBroken) as e:
        rec.open_event(K2, raw, LINE)
    assert e.value.why == "key"


def test_an_event_of_another_line_is_refused(rec):
    raw = rec.seal_event(K, OTHER, ev())
    with pytest.raises(RecordBroken) as e:
        rec.open_event(K, raw, LINE)
    assert e.value.why == "line"


def test_a_flipped_byte_of_the_ciphertext_is_refused(rec):
    raw = bytearray(rec.seal_event(K, LINE, ev()))
    raw[-1] ^= 0x01
    with pytest.raises(RecordBroken) as e:
        rec.open_event(K, bytes(raw), LINE)
    assert e.value.why == "key", "порча шифротекста — не тот отказ"


def test_a_cut_record_is_refused(rec):
    raw = rec.seal_event(K, LINE, ev())
    with pytest.raises(RecordBroken) as e:
        rec.open_event(K, raw[:-5], LINE)
    assert e.value.why == "cut", e.value.why


def test_garbage_is_not_a_record(rec):
    with pytest.raises(RecordBroken):
        rec.open_event(K, b"\x00" * 64, LINE)


def test_a_tail_record_is_not_an_event_and_back(rec):
    tail = rec.seal_event(K, LINE, ev(), tail=True)
    assert rec.open_event(K, tail, LINE, tail=True) == ev()
    with pytest.raises(RecordBroken):
        rec.open_event(K, tail, LINE)
    with pytest.raises(RecordBroken):
        rec.open_event(K, rec.seal_event(K, LINE, ev()), LINE, tail=True)


def test_the_ciphertext_is_padded_to_a_step(rec):
    """Объём записи не выдаёт длину решения: близкие по размеру события — одной длины."""
    assert len(rec.seal_event(K, LINE, ev(name="a"))) == len(rec.seal_event(K, LINE, ev(name="a" * 20)))


def test_a_counts_batch_opens_back_with_its_side(rec):
    for side in ("a", "b"):
        raw = rec.seal_counts(K, LINE, side, batch(3, side))
        assert rec.open_counts(K, raw, LINE) == (side, batch(3, side))
        kind, line, _e, n = rec.head(raw)
        assert (kind, line, n) == (side, LINE, 3), rec.head(raw)


def test_a_counts_batch_with_a_foreign_key_or_line_is_refused(rec):
    raw = rec.seal_counts(K, LINE, "a", batch())
    with pytest.raises(RecordBroken) as e:
        rec.open_counts(K2, raw, LINE)
    assert e.value.why == "key"
    with pytest.raises(RecordBroken) as e:
        rec.open_counts(K, rec.seal_counts(K, OTHER, "a", batch()), LINE)
    assert e.value.why == "line"


def test_an_event_is_not_opened_as_counts_and_back(rec):
    with pytest.raises(RecordBroken):
        rec.open_counts(K, rec.seal_event(K, LINE, ev()), LINE)
    with pytest.raises(RecordBroken):
        rec.open_event(K, rec.seal_counts(K, LINE, "a", batch()), LINE)


def test_split_gives_back_the_records_one_by_one(rec):
    parts = [rec.seal_event(K, LINE, ev(i)) for i in (1, 2)] + [rec.seal_counts(K, LINE, "b", batch(1, "b"))]
    assert rec.split(b"".join(parts)) == parts
    assert rec.split(b"") == []


@pytest.mark.parametrize("where", ["body", "head"])
def test_split_refuses_a_cut_tail_as_cut(rec, where):
    """Оборвано посреди шифротекста или посреди заголовка последней записи — `cut`, а не «не запись»."""
    parts = [rec.seal_event(K, LINE, ev(i)) for i in (1, 2)]
    blob = b"".join(parts)
    cut = blob[:len(parts[0]) + 10] if where == "head" else blob[:-3]
    with pytest.raises(RecordBroken) as e:
        rec.split(cut)
    assert e.value.why == "cut", e.value.why


def test_split_refuses_garbage_after_the_records_as_form(rec):
    parts = [rec.seal_event(K, LINE, ev(1))]
    with pytest.raises(RecordBroken) as e:
        rec.split(parts[0] + b"\x00" * 64)
    assert e.value.why == "form", e.value.why

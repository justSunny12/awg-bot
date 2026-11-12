"""Правило чтения журнала гостя на диске и сегмент эпохи одной записью (util/rsvjrn/segments.py:
Store(epoch_cut=True) — events, last, put_epoch, drop_events_after, drop_events_upto).

Сегмент большей эпохи, начатый с номера n, отрезает записи меньших эпох с номером n и дальше:
эпоха, взятая с точки F (возврат права записи гостю — номера после F переходят новой эпохе),
отменяет прежний хвост после F, даже пока его записи лежат на диске. Там, где номера не
переиспользуются, правило ничего не меняет; хранилище журнала основы у резерва читается без
правила, как прежде.

Цена ошибки: после перезагрузки резерва база гостя собирается из прежнего хвоста вместо
событий новой эпохи (или из их смеси); обрыв питания между обрезкой и записью новой эпохи
теряет и хвост, и решения после возврата права записи; на прежних раскладках правило
прячет живые записи.
"""
from __future__ import annotations

import pytest

from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.segments import SEG_MAX, Store
from tests.unit.test_rsvjrn_segments import rec

pytestmark = pytest.mark.unit


def heads(recs: list[bytes]) -> list[tuple[int, int]]:
    return [(event.head(r).e, event.head(r).n) for r in recs]


# ── прежние раскладки: правило ничего не меняет ─────────────────────────────

def test_epochs_after_each_other_are_read_whole(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 6)])
    st.append_events([rec(i, 4) for i in range(6, 9)])
    st.append_events([rec(i, 6) for i in range(9, 11)])
    assert heads(st.events()) == [(3, 1), (3, 2), (3, 3), (3, 4), (3, 5), (4, 6), (4, 7), (4, 8), (6, 9), (6, 10)]
    assert heads(st.events(after=4, epoch=4)) == [(4, 6), (4, 7), (4, 8)]
    assert st.last() == (6, 10)


def test_one_epoch_over_several_segments_is_read_whole(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    big = SEG_MAX // 2 + 1024
    st.append_events([rec(1, 5, pad=big)])
    st.append_events([rec(2, 5, pad=big)])
    st.append_events([rec(3, 5)])
    assert len(list(tmp_path.iterdir())) >= 2, "условие: эпоха в нескольких сегментах"
    st.append_events([rec(4, 6)])
    assert heads(st.events()) == [(5, 1), (5, 2), (5, 3), (6, 4)] and st.last() == (6, 4)


def test_a_later_epoch_segment_cuts_the_earlier_epochs_records_from_its_start(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 8)])
    st.append_events([rec(i, 5) for i in range(4, 6)])
    assert heads(st.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5)]
    assert heads(st.events(after=3, epoch=3)) == [], "отрезанное читается по своей эпохе"
    assert st.last() == (5, 5)


# ── сегмент эпохи одной записью ─────────────────────────────────────────────

def test_put_epoch_switches_from_the_old_tail_to_the_new_epoch_at_once(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 8)])
    before = heads(st.events())
    st.put_epoch(5, 4, [rec(4, 5), rec(5, 5)])
    assert heads(st.events()) == before[:3] + [(5, 4), (5, 5)], "смесь прежнего хвоста и новой эпохи"
    assert st.last() == (5, 5)
    assert st.drop_events_after(3, 5) == 4
    assert heads(st.events()) == before[:3] + [(5, 4), (5, 5)], "уборка изменила то, что читается"


def test_an_empty_epoch_segment_still_cuts_the_old_tail(tmp_path):
    """Событий новой эпохи нет (весь хвост заменён) — пустой сегмент-метка: иначе после
    перезагрузки открылся бы прежний хвост."""
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 8)])
    st.put_epoch(5, 4, [])
    assert heads(st.events()) == [(3, 1), (3, 2), (3, 3)] and st.last() == (3, 3)
    st.append_events([rec(4, 5)])
    assert heads(st.events(after=3)) == [(5, 4)], "новое событие эпохи — не после метки"


def test_a_cleanup_broken_in_the_middle_changes_nothing_that_is_read(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 6)])
    st.path.joinpath("ev-3-6.seg").write_bytes(b"".join(rec(i, 3) for i in range(6, 9)))
    st.put_epoch(5, 4, [rec(4, 5)])
    want = heads(st.events())
    (tmp_path / "ev-3-6.seg").unlink()                       # уборка сняла один сегмент и оборвалась
    assert heads(st.events()) == want == [(3, 1), (3, 2), (3, 3), (5, 4)]
    assert st.last() == (5, 4)


def test_put_epoch_takes_only_its_epoch_from_its_start_in_a_row(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    with pytest.raises(event.RecordError):
        st.put_epoch(5, 4, [rec(4, 5), rec(5, 6)])
    with pytest.raises(event.RecordError):
        st.put_epoch(5, 4, [rec(5, 5)])
    assert list(tmp_path.iterdir()) == [], "отказ оставил файл"


def test_put_epoch_replaces_the_segment_with_the_same_start(tmp_path):
    st = Store(tmp_path, epoch_cut=True)
    st.put_epoch(5, 4, [])
    st.put_epoch(5, 4, [rec(4, 5), rec(5, 5)])
    assert heads(st.events()) == [(5, 4), (5, 5)]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ev-5-4.seg"]


def test_compaction_drops_cut_records_and_does_not_bring_them_back(tmp_path):
    """Снимок снял сегмент новой эпохи целиком — отрезанные им записи прежней эпохи уходят тем же
    проходом, а не начинают читаться снова."""
    st = Store(tmp_path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 9)])
    st.put_epoch(5, 4, [rec(4, 5), rec(5, 5)])
    st.drop_events_upto(5)
    assert heads(st.events()) == [] and st.last() == (0, 0)


def test_the_primarys_journal_at_the_reserve_is_read_as_before(tmp_path):
    """Хранилище журнала основы у резерва — без правила: запись меньшей эпохи под тем же номером
    по-прежнему читается первой, по эпохе — своя."""
    st = Store(tmp_path)
    st.append_events([rec(i, 2) for i in range(1, 8)])
    st.append_events([rec(i, 3) for i in range(5, 9)])
    assert heads(st.events()) == [(2, n) for n in range(1, 8)] + [(3, 8)]
    assert heads(st.events(after=1, epoch=2)) == [(2, n) for n in range(2, 8)]
    st.put_epoch(4, 9, [])
    assert st.last() == (3, 8)

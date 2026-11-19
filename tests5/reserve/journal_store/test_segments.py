"""Записи журнала одной линии на диске (`segments(...)`): сегменты событий по эпохам, пачки счётчиков сторон,
снятие по снимку, обрезка после точки, правило эпох журнала гостя, чужой каталог.

Цена ошибки: события двух эпох в одном сегменте — открытие не отличит хвост старой эпохи; оборванная последняя
запись (пропало питание), прочитанная как целая, — процесс открытия падает и переезд в аварию не состоится, а
дописанная поверх обрыва — все следующие записи нечитаемы; снятие по снимку, задевшее события после него, — база
гостя отстаёт от основы; прежний хвост гостя, не отрезанный новой эпохой, — после перезагрузки резерва база гостя
собирается из отменённых решений; чужой каталог, прочитанный по ссылке, — процесс от root читает любой файл хоста.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.agent.reserve.journal.store.model import SEG_MAX, CntBatch, CntRow, JrnEvent, RecordBroken

K = b"\xab" * 32
LINE = "0a1b2c3d4e5f6a7b"
AT = "2026-11-19T10:00:00+03:00"


@pytest.fixture
def rec(main):
    r = main.store.records()

    def make(i: int, e: int = 7, pad: int = 0) -> bytes:
        return r.seal_event(K, LINE, JrnEvent(i=i, e=e, t="toy_dec", op="U", k='{"id": %d}' % i,
                                              c='{"name": "%s"}' % ("x" * pad), at=AT))
    return make


@pytest.fixture
def crec(main):
    r = main.store.records()

    def make(bn: int, side: str = "a") -> bytes:
        return r.seal_counts(K, LINE, side, CntBatch(host=f"{LINE}:{side}", bn=bn, s0=bn - 1, s1=bn, rows=(
            CntRow(month="2026-11", device=1, rx=bn, tx=bn, rf_rx=0, rf_tx=0),)))
    return make


def heads(j, recs: list[bytes]) -> list[tuple[int, int]]:
    r = j.store.records()
    return [(r.head(x)[2], r.head(x)[3]) for x in recs]


def nums(j, recs: list[bytes]) -> list[int]:
    return [n for _e, n in heads(j, recs)]


def ev_files(path) -> list[str]:
    return sorted(n for n in os.listdir(path) if n.startswith("ev-"))


# ── дописка и чтение ─────────────────────────────────────────────────────────

def test_an_empty_store_reads_as_nothing(main):
    seg = main.store.segments()
    assert seg.events() == [] and seg.last() == (0, 0) and seg.epoch_starts() == {}
    assert seg.counts("a") == [] and seg.counts_last("a") == 0 and seg.events_size() == 0


def test_events_appended_are_read_back_in_order_into_the_keep_dir(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(1), rec(2)])
    seg.append_events([rec(3)])
    assert nums(main, seg.events()) == [1, 2, 3]
    assert nums(main, seg.events(after=2)) == [3], "после номера — только дальше него"
    assert seg.last() == (7, 3)
    assert ev_files(main.keep_dir) == ["ev-7-1.seg"], "одна эпоха, мало байт — один сегмент в каталоге второй стороны"


def test_a_new_epoch_starts_a_new_segment_named_by_its_first_number(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(1, 7), rec(2, 7)])
    seg.append_events([rec(3, 8)])
    assert ev_files(main.keep_dir) == ["ev-7-1.seg", "ev-8-3.seg"]
    assert seg.last() == (8, 3)
    assert seg.epoch_starts() == {7: 1, 8: 3}


def test_a_segment_over_the_limit_is_followed_by_a_new_one(main, rec):
    seg = main.store.segments()
    big = SEG_MAX // 2 + 4096
    seg.append_events([rec(1, pad=big)])
    seg.append_events([rec(2, pad=big)])
    seg.append_events([rec(3)])
    assert len(ev_files(main.keep_dir)) >= 2, "сегмент вырос за предел"
    assert all(n.startswith("ev-7-") for n in ev_files(main.keep_dir))
    assert nums(main, seg.events()) == [1, 2, 3]


def test_reading_by_epoch_gives_only_that_epoch(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(1, 3), rec(2, 3)])
    seg.append_events([rec(3, 5), rec(4, 5)])
    assert heads(main, seg.events(after=0, epoch=5)) == [(5, 3), (5, 4)]
    assert heads(main, seg.events(after=1, epoch=3)) == [(3, 2)]


def test_a_cut_last_record_is_not_read_and_is_cut_off_on_the_next_append(main, rec):
    """Питание пропало посреди дописки: обрыв не читается, следующая дописка обрезает файл и пишет дальше."""
    seg = main.store.segments()
    seg.append_events([rec(1), rec(2)])
    path = main.keep_dir / "ev-7-1.seg"
    whole = path.stat().st_size
    with open(path, "ab") as f:
        f.write(rec(3)[:40])
    assert nums(main, seg.events()) == [1, 2], "оборванная запись прочитана как целая"
    assert seg.last() == (7, 2)
    seg.append_events([rec(3)])
    assert nums(main, seg.events()) == [1, 2, 3], "после обрыва записи не читаются"
    assert path.stat().st_size == whole + len(rec(3)), "файл не обрезан до целой части"


def test_the_size_is_the_bytes_of_the_events_and_the_stamp_follows_the_files(main, rec):
    seg = main.store.segments()
    s0 = seg.stamp()
    seg.append_events([rec(1), rec(2)])
    assert seg.events_size() == len(rec(1)) + len(rec(2))
    s1 = seg.stamp()
    assert s1 != s0, "отпечаток не сменился после дописки"
    assert seg.stamp() == s1, "отпечаток без перемен в каталоге сменился"


# ── снятие по снимку и обрезка после точки ───────────────────────────────────

def test_drop_events_upto_removes_only_what_the_snapshot_holds(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(1, 7), rec(2, 7), rec(3, 7)])
    seg.append_events([rec(4, 8), rec(5, 8)])
    assert seg.drop_events_upto(4) == 4
    assert nums(main, seg.events()) == [5], "снятие задело событие после снимка"
    assert seg.last() == (8, 5)
    assert seg.drop_events_upto(4) == 0, "повтор того же снимка снял ещё"


def test_drop_events_upto_everything_then_append_again(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(1), rec(2)])
    seg.drop_events_upto(10)
    assert seg.events() == [] and seg.last() == (0, 0)
    seg.append_events([rec(11)])
    assert nums(main, seg.events()) == [11]


def test_drop_after_the_point_keeps_the_kept_epoch_and_lets_it_reuse_the_numbers(main, rec):
    seg = main.store.segments()
    seg.append_events([rec(i, 3) for i in range(1, 7)])
    seg.append_events([rec(i, 5) for i in range(4, 6)])
    assert seg.drop_events_after(3, 5) == 3, "снято не три записи прежней эпохи после точки"
    assert heads(main, seg.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5)]
    assert seg.last() == (5, 5)
    assert seg.drop_events_after(3, 5) == 0, "повтор обрезки снял ещё"


# ── пачки счётчиков сторон ───────────────────────────────────────────────────

def test_counts_of_each_side_live_apart(main, crec):
    seg = main.store.segments()
    seg.append_counts("a", [crec(1), crec(2), crec(3)])
    seg.append_counts("b", [crec(1, "b")])
    assert sorted(n for n in os.listdir(main.keep_dir) if n.startswith("cnt-")) == ["cnt-a.seg", "cnt-b.seg"]
    assert nums(main, seg.counts("a", after=1)) == [2, 3]
    assert seg.counts_last("a") == 3 and seg.counts_last("b") == 1
    seg.drop_counts_upto("a", 2)
    assert nums(main, seg.counts("a")) == [3]
    assert nums(main, seg.counts("b")) == [1], "снятие пачек одной стороны задело другую"


def test_a_cut_counts_record_is_dropped_the_same_way(main, crec):
    seg = main.store.segments()
    seg.append_counts("a", [crec(1)])
    with open(main.keep_dir / "cnt-a.seg", "ab") as f:
        f.write(crec(2)[:30])
    assert nums(main, seg.counts("a")) == [1]
    seg.append_counts("a", [crec(2)])
    assert nums(main, seg.counts("a")) == [1, 2]


def test_wipe_removes_every_record(main, rec, crec):
    seg = main.store.segments()
    seg.append_events([rec(1)])
    seg.append_counts("a", [crec(1)])
    seg.append_counts("b", [crec(1, "b")])
    seg.wipe()
    assert seg.events() == [] and seg.counts("a") == [] and seg.counts("b") == []
    assert seg.last() == (0, 0)
    left = os.listdir(main.keep_dir) if main.keep_dir.exists() else []
    assert not [n for n in left if n.endswith(".seg")], f"после wipe остались записи: {left}"


# ── журнал гостя: правило эпох, сегмент эпохи, чужой каталог ─────────────────

@pytest.fixture
def gjrn(guest):
    """Журнал гостя на его диске — пишет сборка гостя в свой каталог."""
    return guest.store.segments()


def test_a_later_epoch_segment_cuts_the_earlier_epochs_records_from_its_start(main, guest, gjrn, rec):
    gjrn.append_events([rec(i, 3) for i in range(1, 8)])
    gjrn.append_events([rec(i, 5) for i in range(4, 6)])
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    assert heads(main, seen.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5)], "прежний хвост не отрезан"
    assert seen.last() == (5, 5)


def test_put_epoch_switches_from_the_old_tail_to_the_new_epoch_at_once(main, guest, gjrn, rec):
    gjrn.append_events([rec(i, 3) for i in range(1, 8)])
    gjrn.put_epoch(5, 4, [rec(4, 5), rec(5, 5)])
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    assert heads(main, seen.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5)], "смесь прежнего хвоста и новой эпохи"
    assert seen.epoch_starts().get(5) == 4


def test_an_empty_epoch_segment_still_cuts_the_old_tail(main, guest, gjrn, rec):
    """Событий новой эпохи нет — сегмент-метка: иначе после перезагрузки открылся бы прежний хвост."""
    gjrn.append_events([rec(i, 3) for i in range(1, 8)])
    gjrn.put_epoch(5, 4, [])
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    assert heads(main, seen.events()) == [(3, 1), (3, 2), (3, 3)] and seen.last() == (3, 3)
    assert seen.epoch_starts().get(5) == 4, "метка эпохи без записей не названа началом"


def test_a_missing_foreign_directory_reads_empty(main, tmp_path):
    seen = main.store.segments(str(tmp_path / "nope"), foreign=True)
    assert seen.events() == [] and seen.last() == (0, 0)


def test_a_link_in_place_of_a_foreign_segment_is_not_read(main, guest, gjrn, rec, tmp_path):
    gjrn.append_events([rec(1, 3)])
    outside = tmp_path / "outside.seg"
    outside.write_bytes(b"".join(rec(i, 3) for i in (2, 3)))
    os.symlink(outside, guest.keep_dir / "ev-3-2.seg")
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    assert nums(main, seen.events()) == [1], "чужой каталог прочитан по ссылке"


def test_a_link_instead_of_the_foreign_directory_reads_empty(main, guest, gjrn, rec, tmp_path):
    gjrn.append_events([rec(1, 3)])
    link = tmp_path / "linked"
    os.symlink(guest.keep_dir, link)
    seen = main.store.segments(str(link), foreign=True)
    assert seen.events() == [], "каталог гостя прочитан по ссылке"


@pytest.mark.parametrize("write", ["append_events", "append_counts", "put_epoch", "drop_upto", "drop_after"])
def test_writing_into_the_foreign_directory_is_refused(main, guest, gjrn, rec, crec, write):
    gjrn.append_events([rec(1, 3), rec(2, 3)])
    before = sorted(os.listdir(guest.keep_dir))
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    calls = {
        "append_events": lambda: seen.append_events([rec(3, 3)]),
        "append_counts": lambda: seen.append_counts("a", [crec(1)]),
        "put_epoch": lambda: seen.put_epoch(5, 2, [rec(2, 5)]),
        "drop_upto": lambda: seen.drop_events_upto(1),
        "drop_after": lambda: seen.drop_events_after(1, 9),
    }
    with pytest.raises(OSError):
        calls[write]()
    assert sorted(os.listdir(guest.keep_dir)) == before, "отказанная запись изменила чужой каталог"


# ── свойства прежних выпусков: повтор номера, одна эпоха на дописку, права, правило эпох ──

def test_a_repeated_number_is_read_once_and_the_first_record_stays(main, rec, crec):
    """Повтор дописки (пропало питание после записи, до подтверждения) — номер читается один раз."""
    seg = main.store.segments()
    first = rec(2)
    seg.append_events([rec(1), first])
    seg.append_events([rec(2, pad=10), rec(3)])
    got = seg.events()
    assert nums(main, got) == [1, 2, 3], nums(main, got)
    assert got[1] == first, "повтор номера подменил первую запись"
    seg.append_counts("a", [crec(1), crec(1)])
    assert nums(main, seg.counts("a")) == [1]


def test_events_of_two_epochs_in_one_append_are_refused_and_nothing_is_written(main, rec):
    seg = main.store.segments()
    with pytest.raises(RecordBroken) as e:
        seg.append_events([rec(1, 7), rec(2, 8)])
    assert e.value.why == "form", e.value.why
    assert seg.events() == [] and ev_files(main.keep_dir) == [], "отвергнутая дописка что-то записала"


def test_the_record_files_and_their_directory_are_private(main, rec, crec, tmp_path):
    """Шифротекст под `K` второй стороны — только владельцу: файлы 0600, заведённый каталог 0700."""
    where = tmp_path / "fresh" / "jrn"
    seg = main.store.segments(str(where))
    seg.append_events([rec(1)])
    seg.append_counts("a", [crec(1)])
    seg.put_epoch(8, 2, [rec(2, 8)])
    seg.drop_events_upto(1)
    for name in os.listdir(where):
        mode = stat.S_IMODE((where / name).stat().st_mode)
        assert mode == 0o600, f"{name}: права {oct(mode)}"
    assert stat.S_IMODE(where.stat().st_mode) == 0o700


def test_the_primarys_journal_at_the_reserve_is_read_without_the_epoch_rule(main, rec):
    """Хранилище основы у второй стороны: запись меньшей эпохи под тем же номером читается первой."""
    seg = main.store.segments()
    seg.append_events([rec(i, 2) for i in range(1, 8)])
    seg.append_events([rec(i, 3) for i in range(5, 9)])
    assert heads(main, seg.events()) == [(2, n) for n in range(1, 8)] + [(3, 8)]
    assert heads(main, seg.events(after=1, epoch=2)) == [(2, n) for n in range(2, 8)]


def test_the_guests_own_journal_in_its_keep_dir_is_read_with_the_epoch_rule(guest, gjrn, rec):
    gjrn.append_events([rec(i, 2) for i in range(1, 8)])
    gjrn.append_events([rec(i, 3) for i in range(5, 9)])
    assert heads(guest, gjrn.events()) == [(2, n) for n in range(1, 5)] + [(3, n) for n in range(5, 9)]

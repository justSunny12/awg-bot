"""Журнал в каталоге другого пользователя (util/rsvjrn/segments.py: Store(foreign=True);
util/rsvjrn/foreign.py) — так его открывают процессы от root: сборка базы гостя и бот резерва.

Каталог — без следования ссылке: ссылка или не каталог читается пустым, снятие ничего не делает,
цель ссылки цела. Перечень, чтение и удаление — относительно дескриптора каталога. Сегментом читается
только обычный файл: ссылка, канал и устройство на его месте не читаются и не вешают чтение, файл
больше предела — тоже. Запись в этом режиме — отказ. Обычные сегменты читаются как прежде, правило
чтения эпох — то же.

Все проверки — на настоящих файлах во временном каталоге; чтение, которое могло бы повиснуть, идёт
в своём потоке, а тест ждёт его конца событием с пределом.

Цена ошибки: гость подкладывает ссылку вместо своего каталога — снятие журнала на возврате удаляет
файлы в чужом каталоге; канал на месте сегмента вешает процесс открытия или бот резерва; огромный
файл съедает память процесса от root.
"""
from __future__ import annotations

import errno
import os
import stat
import threading

import pytest

from awgbot.util.rsvjrn import event, foreign
from awgbot.util.rsvjrn.segments import Store
from tests.unit.test_rsvjrn_segments import crec, rec

pytestmark = pytest.mark.unit


def heads(recs: list[bytes]) -> list[tuple[int, int]]:
    return [(event.head(r).e, event.head(r).n) for r in recs]


def _filled(path) -> Store:
    """Журнал, записанный «гостем» (обычный режим): две эпохи, вторая отрезает хвост первой."""
    st = Store(path, epoch_cut=True)
    st.append_events([rec(i, 3) for i in range(1, 8)])
    st.append_events([rec(i, 5) for i in range(4, 7)])
    st.append_counts("b", [crec(1, "b"), crec(2, "b")])
    return st


def _within(fn, seconds: float = 5.0):
    """Вызов в своём потоке; (закончился ли за предел, результат)."""
    got: list = []
    done = threading.Event()

    def run() -> None:
        try:
            got.append(fn())
        finally:
            done.set()
    threading.Thread(target=run, daemon=True).start()
    return done.wait(seconds), (got[0] if got else None)


# ── обычные сегменты — как прежде ───────────────────────────────────────────

def test_regular_segments_read_the_same_with_the_same_epoch_rule(tmp_path):
    own = _filled(tmp_path / "jrn")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    assert heads(st.events()) == heads(own.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5), (5, 6)]
    assert heads(st.events(after=3, epoch=5)) == heads(own.events(after=3, epoch=5))
    assert heads(st.events(after=3, epoch=3)) == [], "отрезанное правилом эпох читается в чужом каталоге"
    assert st.last() == own.last() == (5, 6)
    assert st.epoch_starts() == own.epoch_starts()
    assert [event.head(r).n for r in st.counts("b")] == [1, 2] and st.counts_last("b") == 2
    assert st.events_size() == own.events_size() > 0
    assert st.stamp() == own.stamp() > 0


def test_a_missing_directory_reads_empty(tmp_path):
    st = Store(tmp_path / "nope", epoch_cut=True, foreign=True)
    assert st.events() == [] and st.last() == (0, 0) and st.counts("b") == [] and st.stamp() == 0
    st.wipe()


# ── каталог — ссылка или не каталог ─────────────────────────────────────────

def test_a_link_instead_of_the_directory_reads_empty_and_the_wipe_spares_its_target(tmp_path):
    victim = tmp_path / "victim"
    _filled(victim)
    (victim / "x.tmp").write_bytes(b"DUMMY")
    before = sorted(os.listdir(victim))
    os.symlink(victim, tmp_path / "jrn")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    assert st.events() == [] and st.last() == (0, 0) and st.counts("b") == [] and st.epoch_starts() == {}
    st.wipe()
    assert sorted(os.listdir(victim)) == before, "снятие через ссылку удалило файлы цели"


def test_a_file_instead_of_the_directory_reads_empty_and_is_not_removed(tmp_path):
    (tmp_path / "jrn").write_bytes(b"DUMMY")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    assert st.events() == []
    st.wipe()
    assert (tmp_path / "jrn").read_bytes() == b"DUMMY"


def test_the_wipe_removes_links_not_their_targets(tmp_path):
    _filled(tmp_path / "jrn")
    outside = tmp_path / "outside.seg"
    outside.write_bytes(b"DUMMY")
    os.symlink(outside, tmp_path / "jrn" / "ev-9-100.seg")
    Store(tmp_path / "jrn", epoch_cut=True, foreign=True).wipe()
    assert outside.read_bytes() == b"DUMMY", "снятие удалило цель ссылки"
    assert not [n for n in os.listdir(tmp_path / "jrn") if n.endswith((".seg", ".tmp"))]


# ── сегмент — не обычный файл ───────────────────────────────────────────────

def test_a_link_in_place_of_a_segment_is_not_read(tmp_path):
    _filled(tmp_path / "jrn")
    other = Store(tmp_path / "other", epoch_cut=True)
    other.append_events([rec(i, 7) for i in range(20, 23)])
    (src,) = [tmp_path / "other" / n for n in os.listdir(tmp_path / "other")]
    os.symlink(src, tmp_path / "jrn" / "ev-7-20.seg")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    assert heads(st.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5), (5, 6)], "ссылка прочитана сегментом"
    assert st.last() == (5, 6)
    assert heads(Store(tmp_path / "jrn", epoch_cut=True).events())[-1] == (7, 22), "условие: по имени — читается"


def test_a_pipe_in_place_of_a_segment_does_not_hang(tmp_path):
    _filled(tmp_path / "jrn")
    os.mkfifo(tmp_path / "jrn" / "ev-7-20.seg")
    os.mkfifo(tmp_path / "jrn" / "cnt-b.1.seg")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    finished, got = _within(lambda: (st.events(), st.counts("b"), st.last()))
    try:
        assert finished, "чтение канала повисло"
        evs, cnts, last = got
        assert heads(evs)[-1] == (5, 6) and [event.head(r).n for r in cnts] == [1, 2] and last == (5, 6)
    finally:
        if not finished:                                  # отпустить повисший поток
            os.close(os.open(tmp_path / "jrn" / "ev-7-20.seg", os.O_WRONLY | os.O_NONBLOCK))


def test_a_device_in_place_of_a_segment_is_not_read(tmp_path):
    _filled(tmp_path / "jrn")
    try:
        os.mknod(tmp_path / "jrn" / "ev-7-20.seg", stat.S_IFCHR | 0o600, os.makedev(1, 5))   # /dev/zero
    except (PermissionError, OSError) as e:
        if getattr(e, "errno", None) not in (errno.EPERM, errno.EACCES, errno.EINVAL):
            raise
        pytest.skip("узел устройства заводит только root")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    finished, got = _within(st.events)
    assert finished and heads(got)[-1] == (5, 6), "устройство прочитано или повесило чтение"


def test_a_link_to_a_device_in_place_of_a_segment_is_not_read(tmp_path):
    _filled(tmp_path / "jrn")
    os.symlink(os.devnull, tmp_path / "jrn" / "ev-7-20.seg")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    finished, got = _within(st.events)
    assert finished and heads(got)[-1] == (5, 6)


def test_a_file_over_the_limit_is_not_read(tmp_path, monkeypatch):
    _filled(tmp_path / "jrn")
    big = tmp_path / "jrn" / "ev-7-20.seg"
    with open(big, "wb") as f:
        f.truncate(4096)                                  # разреженный: места не занимает
    monkeypatch.setattr(foreign, "FILE_MAX", 1024)
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    finished, got = _within(st.events)
    assert finished and heads(got)[-1] == (5, 6)
    monkeypatch.setattr(foreign, "FILE_MAX", 1 << 20)
    assert heads(st.events()) == [(3, 1), (3, 2), (3, 3), (5, 4), (5, 5), (5, 6)], "в пределах — мусор не запись"


# ── запись — отказ ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("write", [
    lambda st: st.append_events([rec(7, 5)]),
    lambda st: st.append_counts("b", [crec(3, "b")]),
    lambda st: st.put_epoch(6, 7, [rec(7, 6)]),
    lambda st: st.drop_events_upto(2),
    lambda st: st.drop_events_after(2, 5),
    lambda st: st.drop_counts_upto("b", 1),
])
def test_writing_is_refused(tmp_path, write):
    _filled(tmp_path / "jrn")
    before = {n: (tmp_path / "jrn" / n).read_bytes() for n in os.listdir(tmp_path / "jrn")}
    with pytest.raises(PermissionError):
        write(Store(tmp_path / "jrn", epoch_cut=True, foreign=True))
    assert {n: (tmp_path / "jrn" / n).read_bytes() for n in os.listdir(tmp_path / "jrn")} == before


def test_the_wipe_removes_segments_and_keeps_the_rest(tmp_path):
    _filled(tmp_path / "jrn")
    (tmp_path / "jrn" / "meta.json").write_text("{}", encoding="utf-8")
    (tmp_path / "jrn" / "x.tmp").write_bytes(b"DUMMY")
    Store(tmp_path / "jrn", epoch_cut=True, foreign=True).wipe()
    assert os.listdir(tmp_path / "jrn") == ["meta.json"]


def test_sizes_and_stamps_count_regular_segments_only(tmp_path):
    own = _filled(tmp_path / "jrn")
    size, stamp = own.events_size(), own.stamp()
    os.symlink(tmp_path / "nowhere", tmp_path / "jrn" / "ev-7-20.seg")
    os.mkfifo(tmp_path / "jrn" / "ev-8-30.seg")
    st = Store(tmp_path / "jrn", epoch_cut=True, foreign=True)
    assert (st.events_size(), st.stamp()) == (size, stamp)

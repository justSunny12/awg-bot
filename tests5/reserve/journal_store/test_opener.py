"""Процесс открытия (`opener().build`): база гостя из снимка, событий основы из хранилища резерва, журнала гостя на
его диске и пачек счётчиков; строка эпохи гостя с точкой и границей `cut`; отказы `OpenerFailed`.

Процесс открытия — своя сборка хранилища над файлом базы гостя (`_make2.open_guest`); база гостя после открытия
читается хранилищем, собранным над её файлом с `guest=True`.

Цена ошибки: события после разрыва, применённые поверх дыры, — база гостя с решениями без их предпосылок; запись
под чужим ключом, принятая за событие, — мусор в базе гостя; журнал гостя, не поднятый после перезагрузки резерва, —
правки людей на резерве пропадают; эпоха гостя не та — при переезде кнопкой гость пишет раньше, чем основа отдала
бота (два писателя), в аварию — не пишет вовсе; граница `cut`, не положенная в строку эпохи той же транзакцией, —
решения бывшей основы после аварийного кода переносятся поверх данных резерва; номера гостя, начатые не после точки,
— основа примет его новые правки за повтор; пачка счётчиков, учтённая снимком и сложенная ещё раз, — трафик удвоен;
открытие поверх неразмеченной базы, не отказавшее кодом, — гость стартует без журнала.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store.model import EpochMark, JrnEvent, OpenerFailed
from awgbot.agent.traffic.model import Delta
from awgbot.proto.types import Moment

from ._make import TOY_DDL, Jst, holding
from ._make2 import EPOCH, K, K_OTHER, make2, open_guest, over, ship, ship_raw, snapshot, table, when

CUT = Moment("2026-11-19T10:00:00+03:00")


class World:
    """Основа держит эпоху `EPOCH`; хранилище резерва; каталоги баз и журнала гостя."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.main = make2(tmp_path, "main")
        holding(self.main)
        with self.main.tx() as cur:
            self.main.store.lift(cur, EPOCH, why="test")
        self.rsv = make2(tmp_path, "rsv")
        self.guest_dir = tmp_path / "guest-jrn"
        self.snap = tmp_path / "snap.db"
        self.n = 0

    def decide(self, *names: str) -> None:
        for name in names:
            self.main.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))

    def after(self, i: int) -> tuple[JrnEvent, ...]:
        return self.main.store.events_after(i, 4096)

    def file(self) -> Path:
        """Новый файл базы гостя из снимка."""
        self.n += 1
        path = self.tmp / f"guest{self.n}.db"
        path.write_bytes(self.snap.read_bytes())
        return path

    def guest(self, path: Path) -> Jst:
        return over(path, self.guest_dir, guest=True)


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)


# ── emergency: эпоха основы + 1, держатель, граница ──────────────────────────

def test_an_emergency_open_gives_the_base_of_the_primary_and_holds_the_next_epoch_with_the_cut(w):
    w.decide("a", "b")
    marks = snapshot(w.main, w.snap)
    w.decide("c", "d")
    w.main.write("UPDATE toy_dec SET name = 'a2' WHERE name = 'a'")
    w.main.write("DELETE FROM toy_dec WHERE name = 'b'")
    shipped = w.after(marks.i)
    ship(w.main, w.rsv, shipped)
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir, cut=CUT)
    last = w.main.store.last_i()
    assert (got.epoch, got.role, got.fork) == (EPOCH + 1, "holder", last), got
    assert (got.events, got.guest_events, got.lost, got.gap, got.gap_n) == (len(shipped), 0, 0, 0, 0), got
    assert got.cut is not None and when(got.cut) == when(CUT), "граница не названа в итоге открытия"
    g = w.guest(path)
    assert table(g, "toy_dec") == table(w.main, "toy_dec"), "база гостя не равна базе основы"
    m = g.meta()
    assert (m.epoch, m.holder, m.role, m.capture) == (EPOCH + 1, "self", "holder", True), m
    assert (m.fork, m.applied) == (last, last), "точка и применённое — не последнее событие основы"
    assert m.cut is not None and when(m.cut) == when(CUT), "граница не в строке эпохи гостя"
    assert len(g.store.tail_rows(("open",))) == got.guest_tail == 0


def test_the_guest_numbers_its_decisions_after_the_point(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.decide("b")
    ship(w.main, w.rsv, w.after(marks.i))
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir)
    g = w.guest(path)
    g.write("INSERT INTO toy_dec (name) VALUES ('guest')")
    assert [ev.i for ev in g.events(got.fork)] == [got.fork + 1], "номер решения гостя — не точка + 1"


def test_an_open_not_by_the_code_puts_no_cut(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir, cut=None)
    assert got.cut is None and w.guest(path).meta().cut is None, "граница без открытия по коду"


def test_a_button_open_follows_the_primary_at_its_epoch_and_refuses_decisions(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.decide("b")
    ship(w.main, w.rsv, w.after(marks.i))
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir, button=True)
    assert (got.epoch, got.role) == (EPOCH, "following"), got
    g = w.guest(path)
    m = g.meta()
    assert (m.epoch, m.holder, m.role) == (EPOCH, "peer", "following"), m
    with pytest.raises(WriteHeld):
        g.write("INSERT INTO toy_dec (name) VALUES ('early')")
    assert [r[1] for r in table(g, "toy_dec")] == ["a", "b"]


# ── разрыв ───────────────────────────────────────────────────────────────────

def test_events_after_a_gap_are_not_taken(w):
    marks = snapshot(w.main, w.snap)
    w.decide("a", "b", "c", "d")
    evs = w.after(marks.i)
    ship(w.main, w.rsv, [ev for ev in evs if ev.i != evs[1].i])
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir)
    # не взято — номера от разрыва по последний у резерва, сам недостающий тоже
    assert (got.fork, got.gap, got.gap_n, got.events) == (evs[0].i, evs[1].i, evs[-1].i - evs[1].i + 1, 1), got
    g = w.guest(path)
    assert [r[1] for r in table(g, "toy_dec")] == ["a"], "события после разрыва применены"
    assert g.meta().applied == evs[0].i


def test_a_record_under_another_key_is_a_gap(w):
    marks = snapshot(w.main, w.snap)
    w.decide("a", "b")
    evs = w.after(marks.i)
    rec = w.main.store.records()
    line = w.main.store.line()
    ship_raw(w.main, w.rsv, [rec.seal_event(K, line, evs[0]), rec.seal_event(K_OTHER, line, evs[1])])
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir)
    assert (got.fork, got.gap) == (evs[0].i, evs[1].i), got
    assert [r[1] for r in table(w.guest(path), "toy_dec")] == ["a"], "событие под чужим ключом применено"


# ── счётчики ─────────────────────────────────────────────────────────────────

def _ship_counts(w: World) -> int:
    with w.main.tx() as cur:
        w.main.store.counts_note(cur, [Delta(device=1, rx=10, tx=20, rf_rx=0, rf_tx=0, handshake=None)])
    line = w.main.store.line()
    batch = w.main.store.counts_out(f"{line}:a")
    assert batch is not None, "условие: пачка основы"
    w.rsv.store.segments().append_counts("a", [w.main.store.records().seal_counts(K, line, "a", batch)])
    return batch.bn


def test_the_primarys_batches_after_the_snapshot_are_counted(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    _ship_counts(w)
    got = open_guest(w.rsv, w.file(), marks, w.guest_dir)
    assert got.counts == 1, got


def test_a_batch_covered_by_the_snapshot_is_not_counted_again(w):
    w.decide("a")
    bn = _ship_counts(w)
    marks = snapshot(w.main, w.snap, cb=bn)
    got = open_guest(w.rsv, w.file(), marks, w.guest_dir)
    assert got.counts == 0, "пачка, учтённая снимком, сложена ещё раз"


# ── журнал гостя ─────────────────────────────────────────────────────────────

def _guest_wrote(w: World, marks) -> tuple[int, list[JrnEvent]]:
    """Первое открытие, гость пишет решения и кладёт их в свой журнал на диске."""
    first = w.file()
    got = open_guest(w.rsv, first, marks, w.guest_dir)
    g = w.guest(first)
    start = g.store.last_i()
    g.write("INSERT INTO toy_dec (name) VALUES ('g1')")
    g.write("INSERT INTO toy_dec (name) VALUES ('g2')")
    evs = list(g.events(start))
    rec, line = g.store.records(), g.store.line()
    g.store.segments().append_events([rec.seal_event(K, line, ev) for ev in evs])
    g.kernel.close()
    return got.epoch, evs


def test_a_reserve_rebooted_while_serving_reopens_with_the_guest_journal(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.decide("b")
    ship(w.main, w.rsv, w.after(marks.i))
    epoch, gevs = _guest_wrote(w, marks)
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir)
    assert (got.epoch, got.role, got.guest_events) == (epoch, "holder", len(gevs)), got
    g = w.guest(path)
    assert [r[1] for r in table(g, "toy_dec")] == ["a", "b", "g1", "g2"], "правки людей на резерве пропали"
    m = g.meta()
    assert (m.epoch, m.holder, m.role) == (epoch, "self", "holder"), m
    assert len(g.store.tail_rows(("open",))) == got.guest_tail
    g.write("INSERT INTO toy_dec (name) VALUES ('g3')")
    assert [ev.i for ev in g.events(gevs[-1].i)] == [gevs[-1].i + 1], "номера гостя переиспользуются после открытия"


def test_a_guest_journal_already_moved_into_the_snapshot_is_not_laid_twice(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    epoch, gevs = _guest_wrote(w, marks)
    moved = dataclasses.replace(marks, moved_e=epoch, moved_upto=gevs[-1].i)
    got = open_guest(w.rsv, w.file(), moved, w.guest_dir)
    assert got.guest_events == 0, "перенесённый в снимок журнал гостя положен второй раз"


# ── отказы ───────────────────────────────────────────────────────────────────

def test_a_base_without_the_journal_schema_is_refused_with_store(w):
    bare = w.tmp / "bare.db"
    con = sqlite3.connect(bare)
    try:
        for statement in TOY_DDL:
            con.execute(statement)
        con.commit()
    finally:
        con.close()
    marks = snapshot(w.main, w.snap)
    with pytest.raises(OpenerFailed) as e:
        open_guest(w.rsv, bare, marks, w.guest_dir)
    assert e.value.why == "store"


def test_a_batch_that_does_not_apply_is_refused_with_journal_and_nothing_is_kept(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.decide("b")
    ship(w.main, w.rsv, w.after(marks.i))
    _ship_counts(w)
    path = w.file()
    with pytest.raises(OpenerFailed) as e:
        open_guest(w.rsv, path, marks, w.guest_dir,
                   counts=lambda c: c.raises("deltas_apply", RuntimeError("счётчики не записаны")))
    assert e.value.why == "journal"
    g = w.guest(path)
    assert [r[1] for r in table(g, "toy_dec")] == ["a"], "события основы пережили отказ сборки"
    assert (g.meta().epoch, g.meta().capture) == (0, False), "строка эпохи пережила отказ сборки"


def test_an_opener_of_another_base_is_refused_with_store_and_touches_nothing(w):
    """Открытие работает на ядре своей сборки: файл базы не её — отказ до любой записи."""
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.decide("b")
    ship(w.main, w.rsv, w.after(marks.i))
    path = w.file()
    w.guest_dir.mkdir(exist_ok=True)
    with pytest.raises(OpenerFailed) as e:
        w.rsv.store.opener().build(str(path), K, marks, str(w.rsv.keep_dir), str(w.guest_dir), button=False,
                                   cut=None)
    assert e.value.why == "store"
    assert [r[1] for r in table(w.rsv, "toy_dec")] == [], "открытие легло в базу своей сборки"
    g = w.guest(path)
    assert [r[1] for r in table(g, "toy_dec")] == ["a"] and g.meta().capture is False


# ── отметка эпохи резерва и хвост гостя ──────────────────────────────────────

def test_the_epoch_mark_of_the_reserve_raises_the_epoch_of_an_emergency_open(w):
    """Основа сменила роль без событий: эпоху, известную резерву, открытие берёт из отметки его хранилища."""
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.rsv.store.segments().epoch_mark_put(EpochMark(line=marks.line, e=EPOCH + 3))
    got = open_guest(w.rsv, w.file(), marks, w.guest_dir)
    assert (got.epoch, got.role) == (EPOCH + 4, "holder"), got


def test_an_epoch_mark_of_another_line_is_not_taken(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    w.rsv.store.segments().epoch_mark_put(EpochMark(line="0000000000000000", e=EPOCH + 3))
    got = open_guest(w.rsv, w.file(), marks, w.guest_dir)
    assert got.epoch == EPOCH + 1, "отметка чужой линии подняла эпоху"


def test_a_guest_journal_overtaken_by_a_later_epoch_of_the_primary_is_the_open_tail_with_its_point(w):
    """Гость писал эпохой 6, основа после этого взяла эпоху выше и писала те же номера: записи гостя — хвост к
    переносу (`open`), его точка — номер перед началом эпохи истории основы."""
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    epoch, gevs = _guest_wrote(w, marks)
    with w.main.tx() as cur:
        w.main.store.lift(cur, epoch + 1, why="test")
    start = w.main.store.last_i()
    w.decide("c")
    ship(w.main, w.rsv, w.after(start))
    path = w.file()
    got = open_guest(w.rsv, path, marks, w.guest_dir)
    assert (got.guest_tail, got.tail_f) == (len(gevs), marks.i), got
    assert (got.epoch, got.role) == (epoch + 2, "holder"), got
    g = w.guest(path)
    assert [ev.i for ev in g.store.tail_rows(("open",))] == [ev.i for ev in gevs], "хвост гостя не под своими номерами"
    assert [r[1] for r in table(g, "toy_dec")] == ["a", "c"], "хвост гостя применён в базу"


def test_without_a_guest_tail_its_point_is_zero(w):
    w.decide("a")
    marks = snapshot(w.main, w.snap)
    got = open_guest(w.rsv, w.file(), marks, w.guest_dir)
    assert (got.guest_tail, got.tail_f) == (0, 0), got

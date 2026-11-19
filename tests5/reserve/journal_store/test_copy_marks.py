"""Отметки копии базы для снимка (`copy_marks`): последние выданные номера события и строки счётчиков в базе курсора.

Цена ошибки: номер по наибольшей строке, а не по выданному, — после подтверждения события и строки уже удалены, снимок
называет 0, и вторая сторона применяет учтённое снимком второй раз (трафик удваивается, решения ложатся дважды);
отметки живой базы вместо копии — снимок называет учтёнными события, записанные после копии, и они теряются.
"""
from __future__ import annotations

from datetime import datetime

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.traffic.model import Delta
from awgbot.proto.types import Moment

from ._make import Jst, holding, make
from ._make2 import make2


def _note(j: Jst, device: int) -> None:
    with j.tx() as cur:
        j.store.counts_note(cur, [Delta(device=device, rx=10, tx=20, rf_rx=0, rf_tx=0,
                                        handshake=Moment(datetime(2026, 11, 19, 10).astimezone().isoformat()))])


def _marks_of_copy(j: Jst, tmp_path, name: str = "copy.db") -> tuple[int, int]:
    path = tmp_path / name
    j.kernel.copy_to(path)
    copy = Kernel(path)
    try:
        with copy.tx() as cur:
            return j.store.copy_marks(cur)
    finally:
        copy.close()


def _issued_counts(j: Jst) -> int:
    got = j.kernel.conn().execute("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_counts'").fetchone()
    return int(got[0]) if got else 0


def test_the_copy_names_the_last_issued_event_and_counts_row(tmp_path):
    j = holding(make2(tmp_path, "cm"))
    j.write("INSERT INTO toy_dec (name) VALUES ('a')")
    j.write("INSERT INTO toy_dec (name) VALUES ('b')")
    _note(j, 1)
    _note(j, 2)
    i, cs = _marks_of_copy(j, tmp_path)
    assert i == j.store.last_i() and i > 0, "номер события копии — не последний выданный"
    assert cs == _issued_counts(j) and cs > 0, "номер строки счётчиков копии — не последний выданный"


def test_acked_events_leave_but_the_copy_still_names_their_numbers(tmp_path):
    j = holding(make(tmp_path, "acked"))
    j.write("INSERT INTO toy_dec (name) VALUES ('a')")
    last = j.store.last_i()
    j.store.acked_put(last)
    assert j.events() == ()
    assert _marks_of_copy(j, tmp_path)[0] == last, "после подтверждения копия назвала 0 вместо выданного номера"


def test_writes_after_the_copy_are_not_in_its_marks(tmp_path):
    j = holding(make(tmp_path, "later"))
    j.write("INSERT INTO toy_dec (name) VALUES ('a')")
    path = tmp_path / "early.db"
    j.kernel.copy_to(path)
    j.write("INSERT INTO toy_dec (name) VALUES ('b')")
    copy = Kernel(path)
    try:
        with copy.tx() as cur:
            i, _cs = j.store.copy_marks(cur)
    finally:
        copy.close()
    assert i == j.store.last_i() - 1, "отметки взяты у живой базы, а не у копии"


def test_a_base_without_journal_tables_gives_zeros(tmp_path):
    j = make(tmp_path, "bare", journal=False)
    assert _marks_of_copy(j, tmp_path) == (0, 0)

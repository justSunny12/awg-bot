"""Отметка эпохи линии в каталоге сегментов (`Segments.epoch_mark`, `epoch_mark_put`): что в ней, атомарная запись,
«нет отметки», снятие записей журнала её не трогает, чужой каталог её не пишет.

Цена ошибки: отметка, потерянная снятием журнала или прочитанная не той линии, — гость открывается эпохой ниже уже
виденной, два держателя под одним номером; испорченная отметка, принятая за эпоху, — гость открывается эпохой из
мусора; запись в чужой каталог — процесс от root пишет в каталог гостя.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.agent.reserve.journal.store.model import EpochMark

LINE = "0a1b2c3d4e5f6a7b"
MARK = "meta.json"                                       # имя файла отметки — договор `Segments.epoch_mark`


def test_no_mark_reads_as_none(main):
    assert main.store.segments().epoch_mark() is None


def test_a_mark_written_reads_back_and_a_later_one_replaces_it(main):
    seg = main.store.segments()
    seg.epoch_mark_put(EpochMark(line=LINE, e=7))
    assert seg.epoch_mark() == EpochMark(line=LINE, e=7)
    seg.epoch_mark_put(EpochMark(line=LINE, e=9))
    assert main.store.segments().epoch_mark() == EpochMark(line=LINE, e=9), "новая отметка не заменила прежнюю"


def test_the_mark_file_is_private_and_nothing_is_left_beside_it(main):
    main.store.segments().epoch_mark_put(EpochMark(line=LINE, e=7))
    assert stat.S_IMODE(os.stat(main.keep_dir / MARK).st_mode) == 0o600
    assert sorted(os.listdir(main.keep_dir)) == [MARK], "после атомарной записи остался временный файл"


def test_a_mark_into_a_directory_not_yet_made_makes_it(main, tmp_path):
    where = tmp_path / "later" / "jrn"
    main.store.segments(str(where)).epoch_mark_put(EpochMark(line=LINE, e=3))
    assert main.store.segments(str(where)).epoch_mark() == EpochMark(line=LINE, e=3)


def test_wiping_the_journal_keeps_the_mark(main):
    seg = main.store.segments()
    seg.epoch_mark_put(EpochMark(line=LINE, e=7))
    seg.wipe()
    assert seg.epoch_mark() == EpochMark(line=LINE, e=7), "снятие записей журнала стёрло отметку эпохи"


@pytest.mark.parametrize("raw", [b"", b"not json", b"[1, 2]", b'{"line": "0a1b2c3d4e5f6a7b"}',
                                 b'{"line": "0a1b2c3d4e5f6a7b", "e": -1}', b'{"line": "0a1b2c3d4e5f6a7b", "e": "7"}',
                                 b'{"line": "0a1b2c3d4e5f6a7b", "e": true}', b'{"line": "", "e": 7}',
                                 b'{"line": 5, "e": 7}', b'{"line": "0a1b2c3d4e5f6a7b", "e": 7, "pad": "' +
                                 b"x" * 8192 + b'"}'])
def test_a_mark_not_of_its_form_reads_as_none(main, raw):
    (main.keep_dir / MARK).write_bytes(raw)
    assert main.store.segments().epoch_mark() is None


def test_a_foreign_directory_reads_the_mark_and_refuses_to_write_it(main, guest):
    guest.store.segments().epoch_mark_put(EpochMark(line=LINE, e=4))
    seen = main.store.segments(str(guest.keep_dir), foreign=True)
    assert seen.epoch_mark() == EpochMark(line=LINE, e=4)
    with pytest.raises(OSError):
        seen.epoch_mark_put(EpochMark(line=LINE, e=5))
    assert seen.epoch_mark() == EpochMark(line=LINE, e=4)


def test_a_link_in_place_of_a_foreign_mark_is_not_followed(main, guest, tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_bytes(b'{"line": "0a1b2c3d4e5f6a7b", "e": 4}')
    os.symlink(target, guest.keep_dir / MARK)
    assert main.store.segments(str(guest.keep_dir), foreign=True).epoch_mark() is None

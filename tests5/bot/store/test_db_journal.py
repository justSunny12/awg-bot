"""Журнал базы бота (`bot/store/db.py`): WAL при `synchronous=FULL`, предел файла журнала, права спутников, судьба
журналов испорченного файла, отложенная транзакция без записи.

Цена ошибки: NORMAL вместо FULL — пропажа питания теряет отметку отправленного уведомления, и оно уходит второй раз;
журнал без предела — файл, который не укорачивается; спутник с правами шире базы — показ чата и выданное читает
посторонний; журнал испорченного файла рядом с новой базой — её чтение подмешало бы чужие кадры.
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import stat

import pytest

from awgbot.bot.place import Place
from awgbot.bot.store import FILE, content, meta, nav, open_store
from awgbot.bot.store.db import WAL_LIMIT
from tests5.bot._hops import Hops


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_the_base_keeps_a_wal_journal_with_full_sync_and_a_size_limit(tmp_path):
    d = open_store(tmp_path)
    try:
        with d.read() as cur:
            assert cur.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert cur.execute("PRAGMA synchronous").fetchone()[0] == 2, "FULL, а не NORMAL"
            assert cur.execute("PRAGMA journal_size_limit").fetchone()[0] == WAL_LIMIT
    finally:
        d.close()
    con = sqlite3.connect(tmp_path / FILE)
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "режим записан в самом файле"
    finally:
        con.close()


def test_the_journal_files_are_the_bots_alone(tmp_path):
    old = os.umask(0o022)
    try:
        d = open_store(tmp_path)
        try:
            meta.set_zone(d, "UTC+3")
            wal = tmp_path / (FILE + "-wal")
            assert wal.exists() and _mode(wal) == 0o600
            for side in ("-wal", "-shm"):
                one = tmp_path / (FILE + side)
                assert not one.exists() or _mode(one) == 0o600, side
        finally:
            d.close()
    finally:
        os.umask(old)


def test_the_journals_of_a_broken_file_do_not_stay_by_the_new_base(tmp_path):
    """Отложенный файл — как был; его журналы sqlite снимает сам, и новая база начинается без чужих кадров."""
    path = tmp_path / FILE
    raw = b"not a base at all\n" * 300
    path.write_bytes(raw)
    tails = {side: f"DUMMY old{side}".encode() for side in ("-wal", "-shm")}
    for side, tail in tails.items():
        (tmp_path / (FILE + side)).write_bytes(tail)
    d = open_store(tmp_path, now=lambda: 0.0)
    try:
        meta.set_zone(d, "UTC+3")
        for side, tail in tails.items():
            one = tmp_path / (FILE + side)
            assert not one.exists() or one.read_bytes() != tail, side
    finally:
        d.close()
    aside = tmp_path / f"{FILE}.broken-19700101000000"
    assert aside.read_bytes() == raw
    d = open_store(tmp_path)
    try:
        assert meta.zone(d) == "UTC+3"
    finally:
        d.close()


async def test_nothing_to_change_is_a_read_and_something_to_change_is_one_write(tmp_path, monkeypatch):
    d = open_store(tmp_path)
    try:
        hops = Hops(d, monkeypatch)
        here = Place(7)
        await d.run(content.take_keys, here, 100)
        await d.run(content.pop, here)
        await d.run(nav.forget, here, (5,))
        await d.run(nav.purge, here)
        assert hops.writes() == 0
        await d.run(nav.set_live, here, 5)
        await d.run(content.add, here, 4, issued=1)
        hops.clear()
        assert await d.run(content.take_keys, here, 100) == [4]
        await d.run(nav.forget, here, (5,))
        assert hops.writes() == 2 and nav.live(d, here) is None and content.pop(d, here) == []
    finally:
        d.close()


@pytest.mark.parametrize("kind, held", [("tx", True), ("lazy", False)])
def test_a_writing_transaction_holds_the_file_from_its_first_read_and_a_lazy_one_does_not(tmp_path, kind, held):
    """`tx` берёт замок записи до чтения: прочитанное в ней не сменит никто до самой записи."""
    d = open_store(tmp_path)
    other = sqlite3.connect(tmp_path / FILE, timeout=0, isolation_level=None)
    try:
        with getattr(d, kind)() as cur:
            cur.execute("SELECT count(*) FROM ui_nav").fetchone()
            with pytest.raises(sqlite3.OperationalError) if held else contextlib.nullcontext():
                other.execute("BEGIN IMMEDIATE")
                other.execute("ROLLBACK")
    finally:
        other.close()
        d.close()


@pytest.mark.parametrize("fail", [True, False])
def test_a_lazy_transaction_rolls_back_on_failure(tmp_path, fail):
    d = open_store(tmp_path)
    try:
        with pytest.raises(RuntimeError) if fail else contextlib.nullcontext():
            with d.lazy() as cur:
                cur.execute("INSERT INTO ui_nav (chat_id, message_id) VALUES (1, 2)")
                if fail:
                    raise RuntimeError("DUMMY")
        assert nav.live(d, Place(1)) == (None if fail else 2)
    finally:
        d.close()



def test_a_refused_commit_does_not_leave_the_base_in_a_transaction(tmp_path):
    """Место на диске кончилось на коммите: следующая запись идёт, как только место появилось, а не после перезапуска."""
    d = open_store(tmp_path)
    try:
        real = d._con

        class Cur:
            def __init__(self, cur):
                self._cur, self.connection = cur, real

            def execute(self, sql, *a):
                if sql == "COMMIT":
                    raise sqlite3.OperationalError("database or disk is full")
                return self._cur.execute(sql, *a)

        class Con:
            def cursor(self):
                return Cur(real.cursor())
        d._con = Con()
        with pytest.raises(sqlite3.OperationalError):
            meta.set_zone(d, "UTC+3")
        d._con = real
        meta.set_zone(d, "UTC+5")
        assert meta.zone(d) == "UTC+5"
    finally:
        d.close()


def test_what_is_taken_out_of_the_base_does_not_stay_in_its_file(tmp_path):
    d = open_store(tmp_path)
    try:
        with d.read() as cur:
            assert cur.execute("PRAGMA secure_delete").fetchone()[0] == 1
    finally:
        d.close()

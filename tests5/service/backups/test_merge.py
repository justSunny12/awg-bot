"""Слияние возврата пользователей с резерва (`merge_return`) и отметка слитого эпизода (`merged`,
`merged_forget`).

Цена ошибки: повтор возврата сливает ту же реплику второй раз (подписки продлеваются дважды, счётчики
складываются); колонка без правила слияния тихо берётся с одной стороны — данные второго сервера теряются;
отказ слияния оставляет полуслитую базу и отметку «эпизод слит»; отметка возврата живёт после его конца.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from awgbot.proto.errors import ApiError

from ._make import Bk


@pytest.fixture
def full(tmp_path, monkeypatch) -> Bk:
    return Bk(tmp_path, monkeypatch, full_schema=True)


def snapshot(b: Bk, name: str) -> str:
    """Согласованный снимок живой базы в файл рядом (как снимок основы и реплика резерва)."""
    path = b.tmp / f"{name}.db"
    b.st.kernel.copy_to(path)
    return str(path)


def test_no_mark_before_any_return(b):
    assert b.api.merged() is None


def test_the_mark_of_a_merged_episode_is_kept_and_forgotten(full):
    base, rep = snapshot(full, "base"), snapshot(full, "rep")
    report = full.api.merge_return(str(full.db), base, rep, False, 3)
    assert full.api.merged() == 3, "отметка слитого эпизода не записана"
    assert (report.profiles, report.devices, report.extensions, report.blocks, report.month_archived) == \
        (0, 0, 0, 0, 0), "слияние одинаковых баз что-то перенесло"
    assert report.lost == []
    full.api.merged_forget()
    assert full.api.merged() is None, "отметка возврата пережила его конец"
    full.api.merged_forget()
    assert full.api.merged() is None, "повтор снятия отметки что-то вернул"


def test_without_an_episode_no_mark_is_written(full):
    full.api.merge_return(str(full.db), snapshot(full, "base"), snapshot(full, "rep"), True)
    assert full.api.merged() is None, "слияние без номера эпизода поставило отметку"


def test_a_later_episode_replaces_the_mark(full):
    full.api.merge_return(str(full.db), snapshot(full, "b1"), snapshot(full, "r1"), False, 1)
    full.api.merge_return(str(full.db), snapshot(full, "b2"), snapshot(full, "r2"), False, 2)
    assert full.api.merged() == 2


def _add_column(path: str | Path, table: str, column: str) -> None:
    with sqlite3.connect(path) as c:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT DEFAULT ''")


def test_a_column_without_a_merge_rule_refuses_and_rolls_back(full):
    """Колонка, которой нет в правилах реестра, — отказ с названием таблицы, базы и отметка — как были."""
    base, rep = snapshot(full, "base"), snapshot(full, "rep")
    for p in (base, rep, str(full.db)):
        _add_column(p, "clients", "dummy_unruled")
    with pytest.raises(ApiError) as e:
        full.api.merge_return(str(full.db), base, rep, False, 7)
    assert e.value.name == "failed" and e.value.data["why"] == "unruled"
    assert "clients" in repr(e.value.data.get("table", e.value.data)), "отказ не называет таблицу"
    assert full.api.merged() is None, "отказ слияния оставил отметку «эпизод слит»"

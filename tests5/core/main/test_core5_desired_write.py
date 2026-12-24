"""Запись принятого образа (`Desired`) — подменой файла через общую запись службы хоста: права 0600 при любой маске,
временный файл не остаётся ни после записи, ни после отказа, прежний образ при отказе цел, корень образов — полный
путь.

Цена ошибки: образ, читаемый не только root, — ключи и адреса принятого состояния у любого пользователя хоста;
остаток временного файла после отказа копится в каталоге; недописанный образ на месте прежнего — служба хоста после
перезапуска поднимает ограждающие ресурсы по мусору.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.core.desired import Desired


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_an_image_is_written_0600_whatever_the_umask_and_no_staged_file_stays(tmp_path):
    root = tmp_path / "desired"
    store = Desired(root)
    store.open()
    old = os.umask(0)
    try:
        store.put("fw", {"a": 1}, 1, lambda _held: None)
    finally:
        os.umask(old)
    path = root / "fw.json"
    assert _mode(path) == 0o600 and _mode(root) == 0o700
    assert sorted(p.name for p in root.iterdir()) == ["fw.json"]
    got = store.get("fw")
    assert got is not None and (got.gen, got.body) == (1, {"a": 1})


def test_a_failed_write_keeps_the_old_image_and_leaves_no_staged_file(tmp_path, monkeypatch):
    root = tmp_path / "desired"
    store = Desired(root)
    store.open()
    store.put("fw", {"a": 1}, 1, lambda _held: None)
    before = (root / "fw.json").read_bytes()

    def broken(_src, _dst):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        store.put("fw", {"a": 2}, 2, lambda _held: None)
    monkeypatch.undo()
    assert (root / "fw.json").read_bytes() == before
    assert sorted(p.name for p in root.iterdir()) == ["fw.json"], "временный файл остался после отказа"


def test_an_image_root_that_is_not_a_full_path_is_refused(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Desired(type(tmp_path)("desired"))
    store.open()
    with pytest.raises(ValueError):
        store.put("fw", {"a": 1}, 1, lambda _held: None)
    assert not any((tmp_path / "desired").iterdir())

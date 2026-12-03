"""Запись подменой (`core/os/fileops.py`, `write`): временный файл рядом, запись на диск,
переименование.

Цена ошибки: временное имя, общее у двух записей одного пути из одного процесса, — вторая
запись убирает недописанный файл первой, первая ставит на место чужой недописанный или падает
посреди записи; файл с закрытым ключом достаётся не тому вызову.
"""
from __future__ import annotations

import os
import threading

from awgbot.core.os import fileops

LIMIT_S = 20.0                       # потолок ожидания события в тесте


def test_two_writes_of_one_path_from_one_process_do_not_share_the_staged_file(tmp_path, monkeypatch):
    path = str(tmp_path / "link.conf")
    real_fsync = os.fsync
    first = threading.Event()
    go = threading.Event()
    box: dict[str, BaseException] = {}

    def held_fsync(fd: int) -> None:
        if threading.current_thread() is writer and not first.is_set():
            first.set()                                   # первая запись дописала и стоит перед переименованием
            assert go.wait(LIMIT_S)
        real_fsync(fd)

    def run() -> None:
        try:
            fileops.write(path, b"first\n")
        except BaseException as e:                        # noqa: BLE001 — отказ потока видит тест
            box["err"] = e

    monkeypatch.setattr(os, "fsync", held_fsync)
    writer = threading.Thread(target=run)
    writer.start()
    try:
        assert first.wait(LIMIT_S), "первая запись не дошла до диска"
        fileops.write(path, b"second\n")
    finally:
        go.set()
        writer.join(LIMIT_S)
    assert "err" not in box, f"первая запись сорвалась: {box.get('err')!r}"
    with open(path, "rb") as f:
        assert f.read() == b"first\n", "на месте файла — не то, что записано последним"
    assert sorted(os.listdir(tmp_path)) == ["link.conf"], "временный файл остался"


def test_a_failed_write_leaves_no_staged_file(tmp_path):
    path = str(tmp_path / "link.conf")
    os.mkdir(path)                                        # на месте файла каталог: переименование отказывает
    try:
        fileops.write(path, b"DUMMY\n")
    except OSError:
        pass
    else:
        raise AssertionError("запись на место каталога прошла")
    assert sorted(os.listdir(tmp_path)) == ["link.conf"], "временный файл остался после отказа"

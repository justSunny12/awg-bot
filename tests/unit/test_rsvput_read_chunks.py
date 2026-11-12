"""Чтение файла из каталога гостя (`infra/rsvput.read`, `rsvzone.guest_read`) — кусками, без
буфера под весь предел.

- предел в терабайт, файл в килобайт: файл читается целиком, у системы не просится
  больше, чем файл и байт за ним, и не больше куска за раз;
- файл больше предела — отказ чтения, как прежде; файл, выросший после проверки
  размера, — тоже: читается не дальше предела и байта за ним;
- память кончилась посреди чтения — тот же отказ чтения (`OSError`), а не падение
  вызывающего: снимок с диска при возврате и при открытии читается под `except OSError`.

Цена ошибки: на хосте в 1–2 ГБ чтение маленького `rep.bin` с пределом базы (гигабайты)
падает `MemoryError` — такт возврата падает каждые три секунды, открытие пакетом без
журнала срывается с трассой.
"""
from __future__ import annotations

import errno
import os

import pytest

from awgbot.infra import rsvput, rsvzone

pytestmark = pytest.mark.unit

TB = 1 << 40


@pytest.fixture()
def asked(monkeypatch):
    sizes: list[int] = []
    real = os.read

    def counting(fd, n):
        sizes.append(n)
        return real(fd, n)
    monkeypatch.setattr(rsvput, "_read", counting)
    return sizes


def test_a_small_file_under_a_terabyte_limit_is_read_without_asking_for_the_limit(tmp_path, asked):
    path = tmp_path / "rep.bin"
    data = os.urandom(1024)
    path.write_bytes(data)
    assert rsvput.read(path, TB) == data
    assert asked and max(asked) <= len(data) + 1, f"просили больше, чем файл и байт за ним: {asked}"


def test_a_file_of_several_chunks_comes_whole(tmp_path, asked):
    path = tmp_path / "rep.bin"
    data = os.urandom(rsvput.CHUNK * 2 + 17)
    path.write_bytes(data)
    assert rsvput.read(path, TB) == data
    assert max(asked) <= rsvput.CHUNK


def test_a_file_over_the_limit_is_refused(tmp_path):
    path = tmp_path / "rep.bin"
    path.write_bytes(b"x" * 100)
    with pytest.raises(OSError) as ei:
        rsvput.read(path, 99)
    assert ei.value.errno == errno.EFBIG
    assert rsvput.read(path, 100) == b"x" * 100


def test_a_file_grown_after_the_size_check_is_read_no_further_than_the_limit(tmp_path, monkeypatch, asked):
    path = tmp_path / "rep.bin"
    path.write_bytes(b"x" * 10)
    real_open = rsvput._open

    def grows(p):
        fd, size = real_open(p)
        with open(path, "ab") as f:                       # гость дописал файл между проверкой и чтением
            f.write(b"y" * 1000)
        return fd, size
    monkeypatch.setattr(rsvput, "_open", grows)
    with pytest.raises(OSError) as ei:
        rsvput.read(path, 50)
    assert ei.value.errno == errno.EFBIG
    assert sum(asked) <= 51, asked


def test_running_out_of_memory_is_the_same_read_refusal(tmp_path, monkeypatch):
    path = tmp_path / "rep.bin"
    path.write_bytes(b"x" * 10)

    def no_memory(fd, n):
        raise MemoryError
    monkeypatch.setattr(rsvput, "_read", no_memory)
    with pytest.raises(OSError) as ei:
        rsvzone.guest_read(path)
    assert ei.value.errno == errno.ENOMEM
    assert rsvput.read_json(path) == {}, "JSON гостя при нехватке памяти — не пусто"


def test_the_guest_read_keeps_its_limit(tmp_path, asked):
    path = tmp_path / "rep.bin"
    path.write_bytes(b"z" * 64)
    assert rsvzone.guest_read(path) == b"z" * 64
    assert max(asked) <= 65, f"чтение снимка просит буфер под предел базы: {asked}"

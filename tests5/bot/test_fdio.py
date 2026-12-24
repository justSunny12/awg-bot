"""Часть интерфейса дескриптором (`proto/fdio.py`) — одно правило чтения и один предел у агента и бота.

Цена ошибки: предел, разошедшийся между сторонами, — часть, которую одна сторона отдала, другая не принимает, и она
возвращается на каждом привете; чтение, закрывшее чужой дескриптор, — вызывающий закрывает чужой номер.
"""
from __future__ import annotations

import os

from awgbot.proto import fdio


def test_a_part_up_to_the_limit_is_read_from_the_start_and_over_it_is_not_taken():
    fd = fdio.fd_of(b"abcd")
    try:
        os.lseek(fd, 2, os.SEEK_SET)
        assert fdio.read_fd(fd, 4) == b"abcd", "файл читается не с начала"
        assert fdio.read_fd(fd, 3) is None
        os.fstat(fd)                                  # дескриптор вызывающего не закрыт
    finally:
        os.close(fd)


def test_a_pipe_is_read_from_where_it_stands():
    r, w = os.pipe()
    try:
        os.write(w, b"xyz")
        os.close(w)
        assert fdio.read_fd(r, 3) == b"xyz"
    finally:
        os.close(r)


def test_both_sides_take_the_one_limit():
    from awgbot.agent.channels.telegram import _ui
    from awgbot.bot import uipart
    assert _ui.PART_MAX is fdio.PART_MAX and uipart.PART_MAX is fdio.PART_MAX

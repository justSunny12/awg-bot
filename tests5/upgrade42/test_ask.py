"""Вопрос резолверу: занятый порт, чужой и пустой ответ — не «отвечает». Сервер — настоящий сокет на 127.0.0.1."""
from __future__ import annotations

import socket
import struct
import threading

import pytest

from awgbot.upgrade42.ask import ask

OK, SERVFAIL = 0x8180, 0x8182


def served(reply) -> tuple[int, list[bytes], socket.socket]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    heard: list[bytes] = []

    def loop() -> None:
        while True:
            try:
                data, who = s.recvfrom(4096)
            except OSError:
                return
            heard.append(data)
            if (said := reply(data, len(heard))) is not None:
                s.sendto(said, who)
    threading.Thread(target=loop, daemon=True).start()
    return s.getsockname()[1], heard, s


def reply(flags: int, found: int, shift: int = 0):
    return lambda data, _n: struct.pack("!6H", (data[0] * 256 + data[1] + shift) % 65536, flags, 1, found, 0, 0) + data[12:]


@pytest.mark.parametrize("flags, found, shift, own, name", [
    (OK, 1, 0, True, True), (SERVFAIL, 0, 0, True, False), (SERVFAIL, 1, 0, True, False), (OK, 0, 0, True, False), (OK, 1, 1, False, False), (0x0100, 1, 0, False, False)])
def test_what_counts_as_an_answer(flags, found, shift, own, name):
    port, _heard, s = served(reply(flags, found, shift))
    with s:
        assert ask("127.0.0.1", "", port, 1, 0.3) is own
        assert ask("127.0.0.1", "example.com", port, 1, 0.3) is name


def test_silence_is_not_an_answer_and_a_late_one_is():
    port, heard, s = served(lambda data, n: reply(OK, 1)(data, n) if n == 3 else None)
    with s:
        assert ask("127.0.0.1", "", port, 1, 0.2) is False
        assert ask("127.0.0.1", "", port, 2, 0.2) is True and len(heard) == 3


def test_the_question_itself_goes_nowhere_outside():
    port, heard, s = served(reply(OK, 1))
    with s:
        ask("127.0.0.1", "", port, 1, 0.3)
        ask("127.0.0.1", "example.com", port, 1, 0.3)
    assert heard[0][12:] == b"\x07version\x04bind\0" + struct.pack("!2H", 16, 3)
    assert heard[1][12:] == b"\x07example\x03com\0" + struct.pack("!2H", 1, 1)


def test_a_closed_port_is_a_refusal():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert ask("127.0.0.1", "", port, 1, 0.1) is False

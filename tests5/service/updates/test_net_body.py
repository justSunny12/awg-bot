"""Тело ответа GitHub: общий срок и обрыв посреди тела.

Цена ошибки: канал зажат, архив идёт струйкой без обрыва — поток ступени обновления занят часами, а шлюз отвечает на
следующие команды «занят»; обрыв посреди архива принят за его конец.
"""
from __future__ import annotations

import io
from email.message import Message

import pytest

from awgbot.agent.updates._net import ATTEMPTS, BODY_S, GitHub
from awgbot.agent.updates.github.release import UpdateError
from awgbot.common import net4


class _Clock:
    now = 0.0


class _Slow(io.BytesIO):
    """Каждая порция приходит через `step` секунд; `length` — сколько тела не дошло (как у `HTTPResponse`)."""

    def __init__(self, body: bytes, *, step: float = 0.0, part: int = 1, length: int = 0) -> None:
        super().__init__(body)
        self._step, self._part, self.length, self.headers = step, part, length, Message()

    def read1(self, size: int = -1) -> bytes:
        _Clock.now += self._step
        return super().read1(self._part)


def _get(monkeypatch, make):
    _Clock.now, opened = 0.0, []
    monkeypatch.setattr(net4, "urlopen", lambda req, timeout: opened.append(1) or make())
    gh = GitHub(sleep=lambda s: None, monotonic=lambda: _Clock.now)
    try:
        return gh.get("https://api.github.com/x", "*/*").body, len(opened)
    except UpdateError:
        return None, len(opened)


def test_a_slow_body_within_the_term_is_whole(monkeypatch):
    assert _get(monkeypatch, lambda: _Slow(b"DUMMY", step=BODY_S / 10)) == (b"DUMMY", 1)


@pytest.mark.parametrize("kw", [{"step": BODY_S / 2}, {"length": 3}], ids=["trickle", "cut"])
def test_a_trickle_and_a_cut_body_are_network_failures(monkeypatch, kw):
    assert _get(monkeypatch, lambda: _Slow(b"DUMMY", **kw)) == (None, ATTEMPTS)

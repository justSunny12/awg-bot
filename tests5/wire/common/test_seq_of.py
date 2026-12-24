"""`envelope.seq_of` — номер принятого тела, общий для обеих сторон канала: начало счёта повторов сессии.

Цена ошибки: сторона, разобравшая номер иначе, принимает повтор слова или отвергает следующее как повтор.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire import envelope

KEY = b"\xab" * 32                     # ключ канала — заглушка


def test_the_number_of_an_accepted_word_is_its_seq():
    raw = envelope.unpack(KEY, envelope.pack(KEY, "ping", {}, now=0, seq=7))
    assert envelope.seq_of(raw) == 7


@pytest.mark.parametrize("got, want", [(5, 5), ("12", 12), ("", 0), (None, 0), (True, 0), (1.5, 0), ("x", 0)])
def test_a_number_not_of_the_form_counts_as_zero(got, want):
    assert envelope.seq_of({"seq": got}) == want
    assert envelope.seq_of({}) == 0

"""Причина «кворум выключен» со слотом: номер — одна-две цифры ASCII; иное — `None`, а не исключение."""
from __future__ import annotations

import pytest

from awgbot.agent.quorum.model import Off


@pytest.mark.parametrize("word", ["slot:²", "slot:٣", "slot:", "slot:123", "slot:-1", "slot:1a"])
def test_a_slot_out_of_shape_is_none(word):
    assert Off.parse(word) is None


def test_a_plain_slot_is_read():
    got = Off.parse("slot:7")
    assert got is not None and got.slot == 7 and got.wire() == "slot:7"

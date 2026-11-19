"""Числа снимка строкой: только цифры ASCII в пределах 64 бит — негодное даёт 0, а не исключение мимо словаря.

Цена ошибки: шлюз шлёт снимок с «²» или строкой в тысячи цифр — исключение выходит из разбора, сессия рвётся на
каждом снимке, канал слота не держится.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import snapshot


@pytest.mark.parametrize("bad", ["²", "٣", "9" * 5000, "9" * 19, "-1", "1.5", "", " 7"])
def test_digits_out_of_shape_are_zero_not_an_exception(bad):
    assert snapshot._digits(bad) == 0


@pytest.mark.parametrize(("good", "want"), [("0", 0), ("42", 42), (7, 7), ("9" * 18, int("9" * 18))])
def test_plain_digits_are_read(good, want):
    assert snapshot._digits(good) == want

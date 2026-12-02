"""Разбор числа из ввода человека (`bot/inputs.parse_uint`): только ASCII-цифры, не длиннее девяти знаков, в
границах; потолок мест — из аннотации договора.

Цена ошибки: «²» или «⑤» роняют обработчик, и диалог висит в состоянии ввода; число за границей договора уходит
агенту и возвращается внутренней ошибкой вместо переспроса.
"""
from __future__ import annotations

import pytest

from awgbot.bot.inputs import DAYS_MAX, DEVICES_MAX, TRAFFIC_GB_MAX, parse_uint


@pytest.mark.parametrize("raw", ["²", "⑤", "٣", "۵", "1٢", "-1", "+1", "1.5", "1 2", "", None, "abc", "1234567890",
                                 "0x10"])
def test_what_is_not_a_plain_ascii_number_is_asked_again(raw):
    assert parse_uint(raw) is None


@pytest.mark.parametrize("raw, want", [("0", 0), (" 42 ", 42), ("007", 7), ("999999999", 999_999_999), (5, 5)])
def test_plain_numbers_up_to_nine_digits_pass(raw, want):
    assert parse_uint(raw) == want


def test_bounds_are_inclusive():
    assert parse_uint("1", lo=1, hi=3) == 1 and parse_uint("3", lo=1, hi=3) == 3
    assert parse_uint("0", lo=1, hi=3) is None and parse_uint("4", lo=1, hi=3) is None


def test_the_ceiling_of_places_is_the_contract_one():
    assert DEVICES_MAX == 10000
    assert parse_uint(str(DEVICES_MAX), hi=DEVICES_MAX) == DEVICES_MAX
    assert parse_uint(str(DEVICES_MAX + 1), hi=DEVICES_MAX) is None
    assert TRAFFIC_GB_MAX == 1_000_000 and DAYS_MAX == 3650

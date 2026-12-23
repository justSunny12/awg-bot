"""Слова заведения устройства (`render/devices/creation.py`): счёт мест и предел профиля — только когда они есть, имя
экранировано, «удали N» — столько, чтобы встало одно новое."""
from __future__ import annotations

import pytest

from awgbot.render.devices import creation as words
from awgbot.render.units import volume


def test_the_prompt_counts_the_seats_only_when_there_is_a_limit():
    counted, plain = words.prompt(1, 3), words.prompt(1, 0)
    assert "1" in counted.split("\n")[0] and "3" in counted.split("\n")[0]
    assert not any(c.isdigit() for c in plain) and counted.split("\n")[1:] == plain.split("\n")[1:]


def test_the_created_device_names_the_limit_of_the_profile_only_when_it_is():
    gb = 2 ** 30
    assert volume(100 * gb) in words.created("A", 100 * gb)
    assert words.created("A", 100 * gb).startswith(words.created("A")) and words.created("A") != words.created("A", gb)
    assert "<b>" not in words.created("<b>") and "&lt;b&gt;" in words.created("<b>")


@pytest.mark.parametrize(("used", "limit", "drop"), [(3, 3, 1), (5, 3, 3)])
def test_a_full_profile_is_told_how_many_to_delete(used, limit, drop):
    assert words.full(used, limit).endswith(f" {drop}")

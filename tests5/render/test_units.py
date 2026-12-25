"""Объём словами: единица по величине (МБ, ГБ, ТБ), в паре — одна по большему; уведомления о трафике — теми же словами.

Цена ошибки: 300 МБ расхода читаются как «0,29 ГБ», а предел в полгигабайта — в уведомлении «0 ГБ»; память и
носитель — с разными единицами в одной паре; ненулевой расход выглядит нулём.
"""
from __future__ import annotations

import pytest

from awgbot.render import traffic
from awgbot.render.devices import card
from awgbot.render.units import disk_lines, pair, traffic_month, volume

MB, GB, TB = 1024 ** 2, 1024 ** 3, 1024 ** 4
THIN = "\u202f"


@pytest.mark.parametrize("size, said", [
    (0, "0 ГБ"), (1, "1 МБ"), (MB * 3 // 2, "2 МБ"), (548 * MB, "548 МБ"), (GB, f"1{THIN}024 МБ"),
    (1025 * MB - 1, f"1{THIN}025 МБ"), (1025 * MB, "1 ГБ"), (int(8.99 * GB), "8,99 ГБ"), (TB - GB, "1023 ГБ"),
    (TB, "1 ТБ"), (TB * 3 // 2, "1,5 ТБ")])
def test_the_unit_follows_the_size(size, said):
    assert volume(size) == said


@pytest.mark.parametrize("used, total, said", [
    (548 * MB, 1000 * MB, f"548/1{THIN}000 МБ"), (548 * MB, 1025 * MB, "0,54/1 ГБ"),
    (3200 * MB, 7812 * MB, "3,13/7,63 ГБ"), (10 * GB, 200 * GB, "10/200 ГБ"), (0, 200 * GB, "0/200 ГБ"),
    (100 * GB, int(1.68 * TB), "0,1/1,68 ТБ"), (1, TB, "0,01/1 ТБ")])
def test_a_pair_has_one_unit_by_the_larger(used, total, said):
    assert pair(used, total) == said


def test_disks_read_as_pairs_two_in_a_line():
    one, two = (10 * GB, 200 * GB), (100 * GB, int(1.68 * TB))
    assert [x.strip() for x in disk_lines([one])] == ["диск 10/200 ГБ"]
    assert [x.strip() for x in disk_lines([one, two, one])] == [
        "диск 1 - 10/200 ГБ · диск 2 - 0,1/1,68 ТБ", "диск 3 - 10/200 ГБ"]


def test_over_the_limit_the_device_card_keeps_one_unit():
    assert card._of(1100 * MB, 1000 * MB) == "1,07 из 0,98 ГБ"
    assert card._of(300 * MB, 1000 * MB) == f"300 из 1{THIN}000 МБ"


def test_a_limit_below_a_gigabyte_is_not_zero_in_words():
    half = GB // 2
    assert traffic_month(half) == "512 МБ в месяц" and traffic_month(0) == "∞ ГБ в месяц"
    assert traffic.reset_client_text(half).endswith("Доступно на текущий месяц: 512 МБ")
    assert traffic.reset_line("A", half) == "A — 512 МБ"


@pytest.mark.parametrize("before, after, said", [
    (0, 100 * GB, "∞ → 100 ГБ"), (50 * GB, 0, "50 ГБ → ∞"), (GB // 2, 2 * TB, "512 МБ → 2 ТБ")])
def test_a_changed_limit_names_both_units(before, after, said):
    assert traffic.traffic_limit_changed_notice(before, after) == f"Лимит трафика изменён: {said} в месяц"

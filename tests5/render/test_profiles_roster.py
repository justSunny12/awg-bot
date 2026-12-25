"""Слова списков профилей администратора: места и расход без предела, единица расхода одна на пару, срок подписки,
блок устройств на связи длиннее своего предела, экранирование имён.

Цена ошибки: «0 из 0» у профиля без предела; «900 из 1,5 ТБ»; истёкший или бессрочный профиль с чужим сроком;
устройства сверх предела пропадают без слова; имя с «<» роняет весь экран."""
from __future__ import annotations

import pytest

from awgbot.render.profiles import roster as words

GB = 1024 ** 3


def test_no_limit_is_infinity_not_zero():
    assert words.seats(2, 0) == "📱 2 из ∞" and words.seats(0, 3) == "📱 0 из 3"
    assert words.spent(5 * GB, 0) == "5 ГБ из ∞"


@pytest.mark.parametrize("used,limit,said", [
    (0, 50 * GB, "0 из 50 ГБ"), (1, 50 * GB, "0,01 из 50 ГБ"), (512 * GB, 2048 * GB, "0,5 из 2 ТБ")])
def test_the_unit_is_one_for_the_pair(used, limit, said):
    assert words.spent(used, limit) == said


@pytest.mark.parametrize("state,said", [
    (dict(expired=True, forever=False, left_s=0, soon=False), words.EXPIRED),
    (dict(expired=False, forever=True, left_s=0, soon=False), words.FOREVER),
    (dict(expired=False, forever=False, left_s=20 * 86400, soon=False), "20 дн."),
    (dict(expired=False, forever=False, left_s=7200, soon=True), "🟡 2 ч")])
def test_the_term_of_a_subscription(state, said):
    assert words.term(**state) == said


def test_devices_over_the_limit_are_counted_and_gateways_stay():
    rows = [words.device(n, f"D{n}", "A", "192.0.2.1") for n in range(9)]
    gw = [words.gateway(1, "G", "192.0.2.9")]
    above = words.OPEN_LINES - 8                       # восемь строк на блок: шесть устройств, «ещё 3» и шлюз
    html = words.devices_fold(rows, gw, above=above)
    assert "· 9</summary>" in html and "<td>ещё 3</td>" in html and html.count("<tr>") == 8
    assert ">D5<" in html and ">D6<" not in html and ">G<" in html
    assert "ещё" not in words.devices_fold(rows[:7], gw, above=above)


def test_names_of_people_are_escaped():
    assert "a&lt;b" in words.device(1, "D", "a<b", "192.0.2.1")[1]
    assert words.device(1, "D", None, "192.0.2.1")[1].startswith(words.NO_OWNER)

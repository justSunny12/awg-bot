"""Разбивка трафика «(↑ … ↓ …)» у экранов администратора: числа — в единице объёма перед ними, без своей подписи; нулевой
объём и выключенная разбивка — без скобок; у карточки устройства с пределом профиля разбивка — до пометки о пределе; у
таблицы трафика — только у объёма, у части через шлюзы — нет.

Цена ошибки: «0,49 из 50 ГБ (↑100 ↓400)» — числа в мегабайтах читаются гигабайтами; «0 ГБ (↑0 ↓0)» на каждом пустом
устройстве; разбивка разрывает «из … ГБ» и пометку предела.
"""
from __future__ import annotations

from awgbot.render.devices.card import AdminFacts, _usage
from awgbot.render.overview import month
from awgbot.render.profiles.card import traffic_value
from awgbot.render.units import GIB, unit_for, updown, volume, volume_split

MIB = 1024 ** 2


def _device(used: int, *, limit: int = 0, profile_limit: int = 0, split: tuple[int, int] | None = None) -> AdminFacts:
    return AdminFacts(name="DUMMY", address="10.8.1.2", owned=True, online=False, seen=None, used=used, limit=limit,
                      profile_limit=profile_limit, rf=None, reasons=frozenset(), holder=None, handover=False, keyed=True,
                      split=split)


def test_the_split_is_in_the_unit_of_the_volume_before_it():
    assert updown((GIB + GIB // 5, 7 * GIB + GIB * 7 // 10), GIB) == " (↑1,2 ↓7,7)"
    assert updown((100 * MIB, 400 * MIB), MIB) == " (↑100 ↓400)"
    assert volume_split(500 * MIB, (100 * MIB, 400 * MIB)) == volume(500 * MIB) + " (↑100 ↓400)"


def test_no_split_and_a_zero_volume_have_no_brackets():
    assert updown(None, GIB) == "" and updown((0, 0), GIB) == ""
    assert volume_split(0, (0, 0)) == volume(0)


def test_the_profile_card_reads_the_split_in_the_unit_of_used_of_limit():
    """Расход в мегабайтах при пределе в гигабайтах: пара — в гигабайтах, разбивка — тоже."""
    used, limit = 500 * MIB, 50 * GIB
    got = traffic_value(used, limit, 0, over=False, split=(100 * MIB, 400 * MIB))
    assert got == traffic_value(used, limit, 0, over=False) + updown((100 * MIB, 400 * MIB), unit_for(used, limit)[1])
    assert got.endswith("(↑0,1 ↓0,39)")
    bonus = traffic_value(GIB, 10 * GIB, 2 * GIB, over=True, split=(GIB // 2, GIB // 2))
    assert bonus.startswith("⛔ ") and bonus.endswith("(+2) ГБ (↑0,5 ↓0,5)")


def test_the_device_card_puts_the_split_before_the_profile_limit_note():
    plain, split = _usage(_device(2 * GIB, profile_limit=50 * GIB)), _usage(_device(2 * GIB, profile_limit=50 * GIB,
                                                                                    split=(GIB, GIB)))
    head, _, note = plain.partition(",")
    assert split == f"{head} (↑1 ↓1),{note}"
    assert _usage(_device(2 * GIB, limit=5 * GIB, split=(GIB, GIB))).endswith("ГБ (↑1 ↓1)")
    assert _usage(_device(2 * GIB, split=(GIB, GIB))) == volume(2 * GIB) + " (↑1 ↓1)"
    assert _usage(_device(2 * GIB)) == volume(2 * GIB)


def test_the_traffic_table_splits_the_volume_and_not_the_part_through_gateways():
    door, used, rf = month.row("A", 2 * GIB, GIB, (GIB + GIB // 2, GIB // 2))
    assert used == volume(2 * GIB) + " (↑1,5 ↓0,5)" and rf == "🇷🇺 " + volume(GIB)
    assert month.row("A", 2 * GIB, GIB) == (door, volume(2 * GIB), rf)
    facts = month.facts(4 * GIB, 3 * GIB, (3 * GIB, GIB), (2 * GIB, GIB))
    assert [v for _, v in facts] == [volume(4 * GIB) + " (↑3 ↓1)", volume(3 * GIB) + " (↑2 ↓1)"]
    small = month.facts(4 * GIB, 600 * MIB, None, (500 * MIB, 100 * MIB))
    assert small[1][1] == volume(600 * MIB) + " (↑500 ↓100)", "часть через шлюзы — в своей единице"
    assert month.facts(4 * GIB, 0, (3 * GIB, GIB), None) == [(month.TOTAL, volume(4 * GIB) + " (↑3 ↓1)")]

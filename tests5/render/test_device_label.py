"""Значок устройства и подпись его кнопки — приоритет прежней версии: шлюз, закрыто не только приостановкой,
только приостановка, передача не принята, на связи, не на связи; причины словами — порядком таблицы.

Цена ошибки: закрытое устройство в списке выглядит живым, приостановленное — заблокированным, или шлюз теряется
среди устройств.
"""
from __future__ import annotations

import pytest

from awgbot.render import blocks, device_label

CASES = [
    # (шлюз, причины, передача, на связи) → значок
    ((True, {"admin_silent"}, True, True), "🛰"),
    ((False, {"paused", "admin_silent"}, True, True), "⛔"),
    ((False, {"traffic_device"}, False, True), "⛔"),
    ((False, {"paused"}, True, True), "⏸️"),
    ((False, set(), True, True), "⏳"),
    ((False, set(), False, True), "🟢"),
    ((False, set(), False, False), "🔴"),
]


@pytest.mark.parametrize("given,want", CASES)
def test_the_icon_follows_the_priority_of_the_previous_version(given, want):
    gateway, reasons, handover, online = given
    assert device_label.icon(gateway=gateway, reasons=frozenset(reasons), handover=handover, online=online) == want


def test_the_label_marks_a_keyless_device_a_holder_and_a_gateway():
    name, holder = "Ноут", "Артём"
    assert device_label.label(name, "🔴", gateway=False, keyless=True, holder=holder) == (
        f"🔴 {name} {device_label.KEYLESS} [{holder}]")
    assert device_label.label(name, "🔴", gateway=False, keyless=False) == f"🔴 {name}"
    gw = device_label.label("NASPi", "🛰", gateway=True, keyless=True, holder="x")
    assert gw == f"{device_label.GATEWAY} NASPi {device_label.GATEWAY_TAG}"
    assert device_label.KEYLESS not in gw and "[x]" not in gw


def test_reasons_keep_the_table_order_and_hide_the_silent_block_from_people():
    got = ["admin_notified", "admin_silent", "expiry"]
    admin = blocks.profile_reasons(got, for_admin=True)
    assert admin == blocks.profile_reasons(list(reversed(got)), for_admin=True) and len(admin) == 3
    assert len(blocks.profile_reasons(got, for_admin=False)) == 2
    assert len(blocks.device_reasons(["paused", "user", "nope"], for_admin=False)) == 2


def test_a_named_device_is_shown_by_its_own_name():
    name = "Ноутбук"
    assert device_label.title(name, keyed=False, address="192.0.2.5") == name
    assert device_label.title(name, keyed=True, address="192.0.2.5") == name


def test_a_nameless_device_gets_the_name_of_the_released_version_by_its_origin():
    """Пир без ключа остаётся «неизвестным» и после переноса из карантина в профиль пользователя (`foreign` снят);
    «Админ» — только пустое имя с ключом."""
    unknown = device_label.title("", keyed=False, address="192.0.2.5")
    assert unknown.endswith(" 192.0.2.5") and unknown != "192.0.2.5", "пир без ключа назван не по адресу"
    assert device_label.title("", keyed=False, address="192.0.2.9") == unknown.replace("192.0.2.5", "192.0.2.9")
    keyed = device_label.title("", keyed=True, address="192.0.2.2")
    assert keyed and "192.0.2.2" not in keyed, "имя устройства с ключом зависит от адреса"
    assert keyed == device_label.title("", keyed=True, address="192.0.2.5") != unknown

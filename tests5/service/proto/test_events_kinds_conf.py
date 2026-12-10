"""Виды полей событий `conf_key` и `host_path`: имя ключа конфига без значения и путь файла на хосте одной строкой.

Цена ошибки: в поле «имя ключа» проходит строка конфига целиком (`PostUp = iptables …`) или кусок закрытого ключа
до его `=` — значение уходит в чат и в письмо; путь с переводом строки ломает уведомление.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.proto import events_types


@pytest.mark.parametrize("value", ["PostUp", "DNS", "postdown", "FwMark", "Key_2", "A" * 32])
def test_a_key_name_fits(value):
    assert events_types.fits("conf_key", value) is True


@pytest.mark.parametrize("value", ["", "PostUp = iptables -A x", "Post Up", "1Key", "A" * 33,
                                   base64.b64encode(b"\xab" * 32).decode()[:-1], "Key\n", 3])
def test_a_value_or_not_a_name_does_not_fit(value):
    assert events_types.fits("conf_key", value) is False


@pytest.mark.parametrize("value, ok", [
    ("/var/lib/awg-core/iface-prev/awg0.conf", True), ("/x/&<y>.conf", True), ("/" + "a" * 511, True),
    ("relative/awg0.conf", False), ("/x\n/y", False), ("/" + "a" * 512, False), ("", False), (None, False),
])
def test_a_host_path_is_absolute_one_line_and_bounded(value, ok):
    assert events_types.fits("host_path", value) is ok

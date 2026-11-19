"""Сторож пределов правила `AllowedIPs`: числа агента (`common.allowedips`) равны строкам файла поставки
`install/gw-wg-allow.list`, по которому конфиг линка проверяет скрипт обвязки шлюза (тот же файл читает служба хоста).

Цена ошибки: правка файла поставки без правки агента (или наоборот) — сервер собирает конфиг линка, который скрипт
шлюза отвергнет при постановке, либо шлюз отвергает документ, который скрипт принял бы.
"""
from __future__ import annotations

import ipaddress

from awgbot.common import allowedips
from awgbot.core.link.allow import ALLOW_PATH


def _limits() -> dict[str, list[str]]:
    got: dict[str, list[str]] = {}
    for raw in ALLOW_PATH.read_text(encoding="utf-8").splitlines():
        parts = raw.split("#", 1)[0].split()
        if parts and parts[0].startswith("allowed_"):
            assert parts[0] not in got, f"строка {parts[0]} в файле поставки дважды"
            got[parts[0]] = parts[1:]
    return got


def test_the_limits_equal_the_lines_of_the_shipped_allow_list():
    lim = _limits()
    assert set(lim) == {"allowed_max", "allowed_min_prefix", "allowed_nets"}, sorted(lim)
    assert lim["allowed_max"] == [str(allowedips.ALLOWED_MAX)]
    assert lim["allowed_min_prefix"] == [str(allowedips.ALLOWED_MIN_PREFIX)]
    assert lim["allowed_nets"] == list(allowedips.ALLOWED_NETS)


def test_an_entry_fits_only_inside_the_ranges_and_not_wider_than_the_prefix():
    fits = allowedips.entry_fits
    assert fits(ipaddress.IPv4Network("10.8.0.0/24"))
    assert fits(ipaddress.IPv4Network("192.168.0.0/16"))
    assert not fits(ipaddress.IPv4Network("10.0.0.0/15")), "шире наименьшего префикса"
    assert not fits(ipaddress.IPv4Network("198.51.100.0/24")), "не частный диапазон"
    assert not fits(ipaddress.IPv4Network("172.15.0.0/16")), "рядом с частным, но не в нём"

"""Форма `host` настроек и проверка адреса сервера модулем конфигураций выносят один приговор: IPv4 или доменное
имя — да; пусто, опечатка в IPv4, IPv6 (с зоной и вложенным IPv4), не имя — нет, с той же причиной.

Цена ошибки: одна сторона пропускает IPv6 или опечатку — адрес, принятый одной настройкой и отвергнутый другой,
уходит в ссылки, и конфигурация не подключится без единого слова об ошибке.
"""
from __future__ import annotations

import pytest

from awgbot.agent.configs.hosts import server_host_check
from awgbot.agent.settings import _parse
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

TABLE = [
    ("203.0.113.7", None),
    ("vpn.example.org", None),
    ("a-b.example.org", None),
    ("", "empty"),
    ("10.8.1.300", "ip_typo"),
    ("2001:db8::1", "host"),
    ("::1", "host"),
    ("fe80::1%eth0", "host"),
    ("::ffff:192.0.2.1", "host"),
    ("bad_name!", "host"),
    ("localhost", "host"),
]


def _form(word: str) -> str | None:
    try:
        _parse._host(word)
    except _parse.Bad as e:
        return str(e.args[0])
    return None


def _setting(word: str) -> str | None:
    try:
        server_host_check(word)
    except ApiError as e:
        return str(e.data.get("why"))
    return None


@pytest.mark.parametrize("word, why", TABLE)
def test_both_checks_give_the_verdict_of_the_table(word, why):
    assert (_form(word), _setting(word)) == (why, why)

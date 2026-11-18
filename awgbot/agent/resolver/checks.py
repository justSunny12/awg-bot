"""checks.py — проверки владельца настроек модуля resolver (`Built.setting_checks`).

Адрес резолвера уходит в каждый следующий конфиг: один IP-адрес без зоны IPv6 (в зоне любые знаки).
Первый обязателен; второй может быть пуст — так он и возвращается, если запись первого не прошла, а
второго до правки не было. Отказ — `invalid{why}` кодами модуля настроек.
"""
from __future__ import annotations

import ipaddress

from awgbot.agent.settings.model import ADDRESS, EMPTY
from awgbot.proto.errors import invalid


def _ip(text: str) -> str:
    try:
        if "%" in text:
            raise ValueError(text)
        ipaddress.ip_address(text)
    except ValueError:
        raise invalid("$.value", ADDRESS) from None
    return text


def dns_first(word: str) -> object:
    text = word
    if not text:
        raise invalid("$.value", EMPTY)
    return _ip(text)


def dns_second(word: str) -> object:
    text = word
    return text if not text else _ip(text)


__all__ = ["dns_first", "dns_second"]

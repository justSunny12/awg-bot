"""Строка «почему доступа нет» главной держателя (`bot/handlers/friend.py`): подписка владельца истекла — по причине,
которую ставит такт сроков, а не по концу периода; конец, прошедший до такта, доступ ещё не закрыл.

Цена ошибки: держатель видит «доступ приостановлен», когда VPN на переданных устройствах ещё работает.
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.bot.handlers import friend


def _terms(status: str) -> SimpleNamespace:
    return SimpleNamespace(pause=None, status=status)


def test_the_expired_line_is_by_the_reason_of_the_expiry_tick():
    assert friend._closed(SimpleNamespace(shown=[]), _terms("expired")) == ("", None)
    assert friend._closed(SimpleNamespace(shown=["expiry"]), _terms("expired")) == ("expired", None)


def test_an_exhausted_limit_goes_before_the_expiry():
    got = friend._closed(SimpleNamespace(shown=["expiry", "traffic_profile"]), _terms("expired"))
    assert got == ("traffic", None)

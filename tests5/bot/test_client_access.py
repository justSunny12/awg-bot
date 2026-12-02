"""Строка «почему доступа нет» главной пользователя (`bot/handlers/client/main.py`): подписка истекла — по причине,
которую ставит такт сроков, а не по концу периода; конец, прошедший до такта, доступ ещё не закрыл.

Цена ошибки: человек видит «доступ приостановлен», когда VPN у него ещё работает.
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.bot.handlers.client import main
from awgbot.render.panel import client as words


def _sub(status: str) -> SimpleNamespace:
    return SimpleNamespace(pause=None, status=status)


def test_the_expired_line_is_by_the_reason_of_the_expiry_tick():
    assert main._access(SimpleNamespace(shown=[]), _sub("expired")) == ("", None)
    assert main._access(SimpleNamespace(shown=["expiry"]), _sub("expired")) == (words.EXPIRED, None)


def test_an_exhausted_limit_goes_before_the_expiry():
    got = main._access(SimpleNamespace(shown=["expiry", "traffic_profile"]), _sub("expired"))
    assert got == (words.TRAFFIC_EXHAUSTED, None)

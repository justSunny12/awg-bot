"""Главная держателя (`bot/handlers/friend.py`). «Почему доступа нет»: подписка владельца истекла — по причине,
которую ставит такт сроков, а не по концу периода; конец, прошедший до такта, доступ ещё не закрыл. Расход — у тех
устройств, где он или предел есть; не поместившиеся названы счётом с дверью в список.

Цена ошибки: держатель видит «доступ приостановлен», когда VPN на переданных устройствах ещё работает.
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.bot.handlers import friend
from awgbot.render.panel import holder as words


def _terms(status: str) -> SimpleNamespace:
    return SimpleNamespace(pause=None, status=status)


def test_the_expired_line_is_by_the_reason_of_the_expiry_tick():
    assert friend._closed(SimpleNamespace(reasons=[]), _terms("expired")) == ("", None)
    assert friend._closed(SimpleNamespace(reasons=["expiry"]), _terms("expired")) == ("expired", None)


def test_an_exhausted_limit_goes_before_the_expiry():
    got = friend._closed(SimpleNamespace(reasons=["expiry", "traffic_profile"]), _terms("expired"))
    assert got == ("traffic", None)


def test_a_pause_given_by_the_agent_is_shown_whatever_the_reasons():
    """Скрытую приостановку агент не отдаёт вовсе: что пришло, то и видно."""
    got = friend._closed(SimpleNamespace(reasons=[]), SimpleNamespace(pause="admin_open", status="active"))
    assert got == ("paused", "admin_open")


def _usage(*rows: tuple[int, int]) -> list[tuple[str, str]]:
    """Расход и предел устройства по порядку; предела профиля нет."""
    held = [SimpleNamespace(device=SimpleNamespace(id=i, name=f"d{i}")) for i in range(len(rows))]
    usage = [SimpleNamespace(month=SimpleNamespace(rx=used, tx=0), limit=limit, profile_limit=0) for used, limit in rows]
    return friend._usage(held, usage)


def test_the_usage_is_only_where_there_is_something_to_say():
    assert [label.split(">")[1].split("<")[0] for label, _ in _usage((0, 0), (5, 0), (0, 9))] == ["d1", "d2"]


def test_the_devices_that_do_not_fit_are_counted_and_not_lost():
    most = words.USAGE_SHOWN
    assert len(_usage(*[(1, 0)] * most)) == most
    rows = _usage(*[(1, 0)] * (most + 2))
    assert len(rows) == most + 1 and "ещё 2" in rows[-1][1] and "fr:list" in rows[-1][1]

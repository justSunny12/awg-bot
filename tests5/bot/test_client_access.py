"""Строка «почему доступа нет» главной пользователя (`bot/handlers/client/main.py`): подписка истекла — по причине,
которую ставит такт сроков, а не по концу периода; конец, прошедший до такта, доступ ещё не закрыл.

Цена ошибки: человек видит «доступ приостановлен», когда VPN у него ещё работает.
"""
from __future__ import annotations

import pathlib
from types import SimpleNamespace

from awgbot.agent.routing.model import Subject, Switch
from awgbot.bot.handlers.client import main
from awgbot.render.panel import client as words


def _sub(status: str, pause: object = None) -> SimpleNamespace:
    return SimpleNamespace(pause=pause, status=status)


def test_the_expired_line_is_by_the_reason_of_the_expiry_tick():
    assert main._access(SimpleNamespace(reasons=[]), _sub("expired")) == ("", None)
    assert main._access(SimpleNamespace(reasons=["expiry"]), _sub("expired")) == (words.EXPIRED, None)


def test_an_exhausted_limit_goes_before_the_expiry():
    got = main._access(SimpleNamespace(reasons=["expiry", "traffic_profile"]), _sub("expired"))
    assert got == (words.TRAFFIC_EXHAUSTED, None)


def test_a_pause_given_by_the_agent_is_shown_whatever_the_reasons():
    """Скрытую приостановку агент не отдаёт вовсе: что пришло, то и видно."""
    got = main._access(SimpleNamespace(reasons=[]), _sub("active", SimpleNamespace(mode="admin_fixed")))
    assert got == (words.PAUSED, "admin_fixed")


def test_the_screens_of_the_user_and_the_holder_read_no_shown():
    """«Как видит владелец» читает только экран администратора; экраны людей — `reasons`, срезанные агентом."""
    root = pathlib.Path(main.__file__).parents[1]
    files = sorted((root / "client").rglob("*.py")) + [root / "friend.py"]
    assert [str(f) for f in files if ".shown" in f.read_text(encoding="utf-8")] == []


def test_a_broken_layer_is_unavailable_to_the_user_and_the_holder():
    """Обвязка сломана: человеку — то же «недоступен», что при молчащем шлюзе; причина — дело администратора."""
    on = Switch(device=1, on=True, owner=3, held=False, allowed=True, gateway=False)
    seen = {st: main.rf_state(Subject(profile=3, state=st, devices=[on], lent=[], on=1, total=1))
            for st in ("broken", "down", "up")}
    assert seen == {"broken": "down", "down": "down", "up": "up"}

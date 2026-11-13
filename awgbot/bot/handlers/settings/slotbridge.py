"""slotbridge.py — экраны слотов шлюзов и то, что для них пока строит прежний слой.

Экраны слотов ходят к модулю слотов агента (handlers/settings/slotcards.py, linkkeys.py, gwtoken.py), но
вокруг них есть части, которых у агента для бота нет:
  • экран «🛰 Шлюзы», куда возвращают «SMB в туннеле», переключение и снятие, — его строки слотов
    собирает прежний слой;
  • строка набора обновлений в карточке — у обновлений своя форма, её виду экрана ещё нет;
  • раздел «🔧 Сервис», куда смена ключей линка и токен бота шлюза возвращают с итогом, — его рисуют
    общие разделы над сервисами.
Сервисы мост берёт из данных события (bot/screens/bridge), а не из рук обработчика.
"""
from __future__ import annotations

from typing import Any

from awgbot.bot.handlers.common import call
from awgbot.bot.screens import bridge


def _legacy() -> Any:
    return bridge.get("services")


async def gateways_screen() -> tuple[str, Any]:
    """(текст, клавиатура) экрана «🛰 Шлюзы»."""
    from .render import gateways_screen as screen
    parts: tuple[str, Any] = await screen(_legacy())
    return parts


async def fleet(slot: int) -> dict | None:
    """Строка набора обновлений карточки слота; у сборки без набора — `None`."""
    read = getattr(_legacy(), "fleet_card", None)
    if not callable(read):
        return None
    got: dict = await call(read, int(slot))
    return got


async def svc_screen() -> tuple[str, Any]:
    """(текст, клавиатура) раздела «🔧 Сервис» сервера."""
    from awgbot.bot import sections
    from awgbot.bot.roles import MAIN
    parts: tuple[str, Any] = await sections.screen("svc", MAIN, _legacy())
    return parts


__all__ = ["fleet", "gateways_screen", "svc_screen"]
